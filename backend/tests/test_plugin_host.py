import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from newsrs.llm_contract import PreparedInput, ProviderError, ProviderFailure, ProviderRequest, execute_provider
from newsrs.plugin_host import PluginTextProvider

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples/plugins/text-template/manifest.json'


@pytest.fixture
def isolated_runtime():
    if not sys.platform.startswith('linux') or not all(Path(path).is_file() for path in ('/usr/bin/bwrap', '/usr/bin/python3', '/usr/bin/prlimit')):
        pytest.skip('Linux bubblewrap and prlimit are required')
    probe = subprocess.run(['/usr/bin/bwrap', '--unshare-user', '--unshare-all', '--disable-userns',
                            '--ro-bind', '/usr', '/usr', '--ro-bind', '/lib', '/lib', '--ro-bind', '/lib64', '/lib64',
                            '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache', '/usr/bin/true'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    if probe.returncode:
        pytest.skip('Isolated user/network namespaces are unavailable')


def request(timeout=5):
    return ProviderRequest('demo-template', PreparedInput('Pokyny', '{"neduveryhodna_zprava":{"titulek":"Testovací zpráva"}}'), 100, timeout)


def provider(path, grants=frozenset({'selected_text'})):
    return PluginTextProvider(path, sha256(path.read_bytes()).hexdigest(), grants)


def make_plugin(tmp_path, code, **changes):
    source = tmp_path / 'provider.py'
    source.write_text(code)
    manifest = {'manifest_version': 1, 'protocol_version': '1.0', 'plugin_id': 'test-plugin', 'version': '1.0.0',
                'kind': 'text-provider', 'entrypoint': source.name, 'entrypoint_sha256': sha256(source.read_bytes()).hexdigest(),
                'capabilities': ['text.generate'], 'permissions': ['selected_text']}
    manifest.update(changes)
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    return path


def test_bundled_example_is_a_real_text_provider(isolated_runtime):
    result = asyncio.run(execute_provider(provider(EXAMPLE), request()))
    assert result.text == 'Ukázkový návrh podle titulku: Testovací zpráva'
    assert result.model == 'newsrs-demo-template/1.0.0'


def test_cli_requires_explicit_grant_and_executes_only_when_approved(isolated_runtime):
    values = {'model': 'demo-template', 'system_instruction': 'Pokyny',
              'source_message': '{"neduveryhodna_zprava":{"titulek":"Zkušební zpráva"}}',
              'max_output_tokens': 100, 'timeout_seconds': 5}
    args = [sys.executable, '-m', 'newsrs.plugin_host', '--manifest', str(EXAMPLE),
            '--manifest-sha256', sha256(EXAMPLE.read_bytes()).hexdigest()]
    denied = subprocess.run(args, input=json.dumps(values), capture_output=True, text=True, timeout=10)
    assert denied.returncode == 1 and not denied.stdout and 'Zkušební zpráva' not in denied.stderr
    allowed = subprocess.run([*args, '--allow-selected-text'], input=json.dumps(values), capture_output=True, text=True, timeout=10)
    assert allowed.returncode == 0 and json.loads(allowed.stdout)['text'].endswith('Zkušební zpráva')
    assert not allowed.stderr


def test_manifest_versions_grants_and_file_hash_fail_before_execution(tmp_path, monkeypatch):
    async def forbidden(*_args, **_kwargs): pytest.fail('invalid plugin was started')
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec', forbidden)
    for changes in ({'protocol_version': '2.0'}, {'manifest_version': 2}, {'kind': 'unknown'},
                    {'capabilities': ['text.generate', 'network']}, {'permissions': ['selected_text', 'network']},
                    {'entrypoint': '../escape.py'}):
        path = make_plugin(tmp_path, 'print("unused")', **changes)
        with pytest.raises(ProviderError) as error: asyncio.run(provider(path).generate(request()))
        assert error.value.category == ProviderFailure.CONFIGURATION
    path = make_plugin(tmp_path, 'print("unused")')
    with pytest.raises(ProviderError) as error: asyncio.run(provider(path, frozenset()).generate(request()))
    assert error.value.category == ProviderFailure.CONFIGURATION
    pinned = provider(path)
    path.write_text(path.read_text() + ' ')
    with pytest.raises(ProviderError): asyncio.run(pinned.generate(request()))
    path = make_plugin(tmp_path, 'print("unused")')
    pinned = provider(path)
    (tmp_path / 'provider.py').write_text('print("replaced")')
    with pytest.raises(ProviderError): asyncio.run(pinned.generate(request()))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux no-follow and FIFO test')
def test_symlink_and_nonregular_entrypoints_are_rejected(tmp_path, monkeypatch):
    async def forbidden(*_args, **_kwargs): pytest.fail('invalid plugin was started')
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec', forbidden)
    path = make_plugin(tmp_path, 'print("unused")')
    (tmp_path / 'provider.py').unlink()
    (tmp_path / 'provider.py').symlink_to('/etc/passwd')
    with pytest.raises(ProviderError): asyncio.run(provider(path).generate(request()))
    (tmp_path / 'provider.py').unlink()
    os.mkfifo(tmp_path / 'provider.py')
    with pytest.raises(ProviderError): asyncio.run(provider(path).generate(request()))


def test_isolated_provider_cannot_reach_synthetic_host_data_or_network(tmp_path, monkeypatch, isolated_runtime):
    marker = tmp_path / 'outside-secret'
    marker.write_text('synthetic-only')
    monkeypatch.setenv('NEWSRS_PLUGIN_TEST_SECRET', 'synthetic-secret')
    with socket.socket() as listener, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as abstract:
        listener.bind(('127.0.0.1', 0)); listener.listen(1)
        name = 'newsrs-plugin-' + os.urandom(12).hex()
        abstract.bind('\0' + name); abstract.listen(1)
        with socket.create_connection(listener.getsockname(), timeout=2):
            client, _ = listener.accept(); client.close()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as check:
            check.connect('\0' + name); client, _ = abstract.accept(); client.close()
        script = f'''import json, os, resource, socket, sys
r=json.load(sys.stdin)
s=socket.socket();s.settimeout(.3)
a=socket.socket(socket.AF_UNIX);a.settimeout(.3)
def connected(sock, address):
 try: sock.connect(address);return True
 except OSError: return False
try:
 open('/work/not-allowed','w').write('x');writable=True
except OSError: writable=False
checks={{'env':bool(os.environ.get('NEWSRS_PLUGIN_TEST_SECRET')), 'file':os.path.exists({str(marker)!r}),
 'tcp':connected(s,('127.0.0.1',{listener.getsockname()[1]})), 'abstract':connected(a,'\\0'+{name!r}), 'writable':writable,
 'memory_limit':resource.getrlimit(resource.RLIMIT_AS)[0], 'file_limit':resource.getrlimit(resource.RLIMIT_NOFILE)[0]}}
print(json.dumps({{'protocol_version':'1.0','plugin_id':r['plugin_id'],'request_id':r['request_id'],
 'status':'ok','result':{{'text':json.dumps(checks),'model':'test-model'}}}}))
'''
        path = make_plugin(tmp_path, script)
        output = asyncio.run(execute_provider(provider(path), request()))
    assert json.loads(output.text) == {'env': False, 'file': False, 'tcp': False, 'abstract': False, 'writable': False,
                                       'memory_limit': 536870912, 'file_limit': 64}
    assert marker.read_text() == 'synthetic-only'


@pytest.mark.parametrize('script', [
    'print("x" * 300000)',
    'import json,sys; r=json.load(sys.stdin); print(json.dumps({"protocol_version":"1.0","plugin_id":r["plugin_id"],"request_id":"wrong","status":"ok","result":{"text":"bad","model":"x"}}))',
    'import sys; sys.stderr.write("synthetic-private-message"); sys.exit(1)',
])
def test_bad_plugin_results_are_bounded_and_do_not_leak(tmp_path, script, isolated_runtime):
    path = make_plugin(tmp_path, script)
    with pytest.raises(ProviderError) as error:
        asyncio.run(execute_provider(provider(path), request()))
    assert error.value.category == ProviderFailure.REMOTE
    assert 'synthetic-private-message' not in str(error.value)


def test_timeout_cleans_up_plugin_process(tmp_path, monkeypatch, isolated_runtime):
    path = make_plugin(tmp_path, 'import time; time.sleep(10)')
    original = asyncio.create_subprocess_exec
    started = []
    async def tracked(*args, **kwargs):
        result = await original(*args, **kwargs); started.append(result); return result
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec', tracked)
    with pytest.raises(ProviderError) as error:
        asyncio.run(execute_provider(provider(path), request(timeout=1)))
    assert error.value.category == ProviderFailure.TIMEOUT
    assert len(started) == 1 and started[0].returncode is not None
