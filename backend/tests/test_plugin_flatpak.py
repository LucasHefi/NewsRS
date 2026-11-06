"""Fail-closed checks for the optional Flatpak text-plugin process."""
import asyncio
from hashlib import sha256
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from newsrs import plugin_flatpak, plugin_host, vst3_flatpak
from newsrs.llm_contract import PreparedInput, ProviderError, ProviderFailure, ProviderRequest, execute_provider
from test_plugin_host import EXAMPLE


def test_snapshot_is_private_bounded_and_cleaned(tmp_path, monkeypatch):
    monkeypatch.setattr(vst3_flatpak,'snapshot_parent',lambda:tmp_path)
    with plugin_flatpak.snapshot(b'plugin code') as (source,marker,digest):
        assert source.read_bytes()==b'plugin code' and digest==sha256(b'plugin code').hexdigest()
        assert source.stat().st_mode & 0o777 == 0o400 and marker.stat().st_mode & 0o077 == 0
        folder=source.parent
    assert not folder.exists()
    for code in (b'', b'x'*(plugin_flatpak.MAX_CODE+1), 'not-bytes'):
        with pytest.raises(ValueError):
            with plugin_flatpak.snapshot(code): pass


def test_crashed_snapshot_is_removed_without_touching_active_or_unrecognized(tmp_path, monkeypatch):
    monkeypatch.setattr(vst3_flatpak,'snapshot_parent',lambda:tmp_path)
    code = '''from pathlib import Path
import os, sys
from newsrs import plugin_flatpak, vst3_flatpak
vst3_flatpak.snapshot_parent=lambda:Path(sys.argv[1])
with plugin_flatpak.snapshot(b'crashed code') as (source, _, _):
 print(source.parent, flush=True)
 os._exit(0)
'''
    result = subprocess.run([sys.executable, '-c', code, str(tmp_path)], capture_output=True, text=True, check=True,
                            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}, timeout=10)
    crashed = Path(result.stdout.strip())
    assert crashed.is_dir()
    unrelated = tmp_path / 'newsrs-text-plugin-unknown'; unrelated.mkdir(mode=0o700)
    (unrelated / 'keep').write_text('untouched')
    linked = tmp_path / 'newsrs-text-plugin-link'; linked.symlink_to(unrelated, target_is_directory=True)
    with plugin_flatpak.snapshot(b'active') as (source, _, _):
        assert not crashed.exists()
        with plugin_flatpak.snapshot(b'concurrent'):
            assert source.read_bytes() == b'active'
        assert source.exists()
    assert (unrelated / 'keep').read_text() == 'untouched'
    assert linked.is_symlink()


def test_snapshot_refuses_when_locking_is_unavailable(monkeypatch):
    monkeypatch.setattr(plugin_flatpak, 'fcntl', None)
    assert not plugin_flatpak.available()
    with pytest.raises(OSError):
        with plugin_flatpak.snapshot(b'code'): pass


def test_command_uses_portal_and_negative_controls_never_execute_plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_flatpak,'available',lambda:True)
    source=tmp_path/'plugin.py';source.write_text('synthetic')
    marker=tmp_path/plugin_flatpak.MARKER;marker.touch()
    actual=plugin_flatpak.command(source,marker,'a'*64,1234)
    assert '--sandbox' in actual and '--no-network' in actual and '--watch-bus' in actual
    assert '--sandbox-expose-path-ro='+str(source) in actual
    assert '--sandbox-expose-path-ro='+str(marker) not in actual
    assert actual[-1]=='run' and actual[5]==str(os.getpid())
    marker_control=plugin_flatpak.command(source,marker,'a'*64,1234,control='marker')
    assert '--sandbox-expose-path-ro='+str(marker) in marker_control and marker_control[-1]=='check'
    network_control=plugin_flatpak.command(source,marker,'a'*64,1234,control='network')
    assert '--sandbox' not in network_control and '--no-network' not in network_control and network_control[-1]=='check'
    with pytest.raises(ValueError):plugin_flatpak.command(source,marker,'a'*64,1234,control='other')
    monkeypatch.setattr(plugin_flatpak,'available',lambda:False)
    with pytest.raises(OSError):plugin_flatpak.command(source,marker,'a'*64,1234)


def test_guard_rejects_network_or_visible_marker_before_plugin_execution(tmp_path):
    source=tmp_path/'plugin.py';source.write_text("raise RuntimeError('must not execute')")
    marker=tmp_path/plugin_flatpak.MARKER;marker.touch()
    env={'HOME':'/tmp','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen(1)
        args=[sys.executable,'-I','-S','-c',plugin_flatpak.GUARD,str(source),str(marker),
              sha256(source.read_bytes()).hexdigest(),str(listener.getsockname()[1]),str(os.getuid()),'check']
        result=subprocess.run(args,env=env,capture_output=True,timeout=5)
        assert (result.returncode,result.stdout)==(97,b'NRSTEXT_GUARD_NETWORK')
    # A closed local port and visible marker fail before any source execution.
    with socket.socket() as spare:
        spare.bind(('127.0.0.1',0));port=spare.getsockname()[1]
    args[-3]=str(port)
    result=subprocess.run(args,env=env,capture_output=True,timeout=5)
    assert (result.returncode,result.stdout)==(97,b'NRSTEXT_GUARD_REJECTED')


def test_failed_negative_control_prevents_plugin_spawn(tmp_path,monkeypatch):
    monkeypatch.setattr(vst3_flatpak,'in_flatpak',lambda:True)
    monkeypatch.setattr(vst3_flatpak,'snapshot_parent',lambda:tmp_path)
    async def deny(*_args):return False
    monkeypatch.setattr(plugin_flatpak,'negative_controls',deny)
    async def forbidden(*_args,**_kwargs):pytest.fail('Untrusted plugin must not be launched')
    monkeypatch.setattr(plugin_host.asyncio,'create_subprocess_exec',forbidden)
    provider=plugin_host.PluginTextProvider(EXAMPLE,sha256(EXAMPLE.read_bytes()).hexdigest(),frozenset({'selected_text'}))
    request=ProviderRequest('demo-template',PreparedInput('synthetic','{}'),100,5)
    with pytest.raises(ProviderError) as error:asyncio.run(execute_provider(provider,request))
    assert error.value.category==ProviderFailure.CONFIGURATION
    assert {item.name for item in tmp_path.iterdir()} == {plugin_flatpak.COORDINATOR}


def test_portal_preflight_requires_portal_inside_flatpak(monkeypatch):
    monkeypatch.setattr(vst3_flatpak,'in_flatpak',lambda:True)
    monkeypatch.setattr(plugin_flatpak,'available',lambda:False)
    assert plugin_host.runtime_available() is False
    monkeypatch.setattr(plugin_flatpak,'available',lambda:True)
    assert plugin_host.runtime_available() is True


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix process groups required')
def test_repeated_cancellation_waits_for_stopped_process():
    async def scenario():
        process = await asyncio.create_subprocess_exec(sys.executable, '-c', 'import time; time.sleep(30)',
                                                       start_new_session=True)
        started, release = asyncio.Event(), asyncio.Event()

        class DelayedWait:
            pid = process.pid

            @property
            def returncode(self):
                return process.returncode

            async def wait(self):
                started.set()
                await release.wait()
                return await process.wait()

        task = asyncio.create_task(plugin_flatpak.stop(DelayedWait()))
        try:
            await asyncio.wait_for(started.wait(), 5)
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(.02)
                assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await asyncio.wait_for(process.wait(), 5) != 0
        finally:
            release.set()
            if process.returncode is None:
                process.kill()
            await process.wait()

    asyncio.run(scenario())
