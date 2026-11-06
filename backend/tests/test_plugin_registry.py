"""Manage pinned text plugins without executing code during registration."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import json
import shutil
from threading import Event
from uuid import uuid4

from newsrs import plugin_registry
from test_lyric_generation import setup_generation
from test_plugin_host import isolated_runtime

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples/plugins/text-template'


def copy_plugin(tmp_path):
    folder = tmp_path / 'example-plugin'
    shutil.copytree(EXAMPLE, folder)
    return folder / 'manifest.json'


def preview(client, manifest):
    result = client.post('/api/v1/text-plugin-registry/inspect', json={'path': str(manifest)})
    assert result.status_code == 200, result.text
    return result.json()


def add(client, manifest, info, revision=None):
    return client.post('/api/v1/text-plugin-registry/add', json={'path': str(manifest),
        'plugin_id': info['plugin_id'], 'version': info['version'], 'manifest_sha256': info['manifest_sha256'],
        'expected_revision': revision, 'confirmed': True})


def remove(client, info, revision):
    return client.post('/api/v1/text-plugin-registry/remove', json={'plugin_id': info['plugin_id'],
        'expected_revision': revision, 'confirmed': True})


def test_disable_and_reenable_plugin_preserves_pin_and_rejects_changed_files(setup_generation, tmp_path, monkeypatch):
    client, payload, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    before = add(client, manifest, info).json()
    assert before['plugins'][0]['enabled'] is True  # old registry records default to enabled
    url = '/api/v1/text-plugin-registry/set-enabled'
    request = {'plugin_id': info['plugin_id'], 'enabled': False, 'confirmed': True, 'expected_revision': before['revision']}
    assert client.post(url, json={**request, 'confirmed': False}).status_code == 422
    disabled = client.post(url, json=request)
    assert disabled.status_code == 200 and not disabled.json()['plugins'][0]['enabled']
    assert client.post(url, json=request).status_code == 409
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'] == []
    data = {key: item for key, item in payload.items() if key != 'endpoint'}
    data.update(model='demo-template', plugin_id=info['plugin_id'], plugin_version=info['version'],
                manifest_sha256=info['manifest_sha256'], confirm_plugin=True)
    assert client.post('/api/v1/lyric-generations/plugin', json=data).status_code == 409
    current = disabled.json()['revision']
    code = manifest.parent / 'provider.py'
    original = code.read_bytes()
    code.write_text('raise SystemExit(1)')
    enable = {**request, 'enabled': True, 'expected_revision': current}
    assert client.post(url, json=enable).status_code == 409
    assert not client.get('/api/v1/text-plugin-registry').json()['plugins'][0]['enabled']
    code.write_bytes(original)
    result = client.post(url, json=enable)
    assert result.status_code == 200 and result.json()['plugins'][0]['enabled']
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'][0]['plugin_id'] == info['plugin_id']


def test_disabling_running_plugin_allows_existing_request_but_denies_new_one(
        setup_generation, tmp_path, monkeypatch, isolated_runtime):
    import newsrs.plugin_host as host
    client, payload, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    code = manifest.parent / 'provider.py'
    code.write_text('import time\ntime.sleep(3)\n' + code.read_text())
    value = json.loads(manifest.read_text())
    value['entrypoint_sha256'] = sha256(code.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(value))
    info = preview(client, manifest)
    registration = add(client, manifest, info).json()
    data = {key: item for key, item in payload.items() if key != 'endpoint'}
    data.update(model='demo-template', plugin_id=info['plugin_id'], plugin_version=info['version'],
                manifest_sha256=info['manifest_sha256'], confirm_plugin=True)
    started = Event()
    processes = []
    original = host.asyncio.create_subprocess_exec
    async def capture_process(*args, **kwargs):
        process = await original(*args, **kwargs)
        processes.append(process)
        started.set()
        return process
    monkeypatch.setattr(host.asyncio, 'create_subprocess_exec', capture_process)
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(client.post, '/api/v1/lyric-generations/plugin', json=data)
        assert started.wait(10), 'Izolovaný proces se nespustil.'
        disabled = client.post('/api/v1/text-plugin-registry/set-enabled', json={'plugin_id': info['plugin_id'],
            'enabled': False, 'confirmed': True, 'expected_revision': registration['revision']})
        assert disabled.status_code == 200 and processes[0].returncode is None
        assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'] == []
        assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'request_key': str(uuid4())}).status_code == 409
        completed = running.result(timeout=15)
    assert completed.status_code == 200 and completed.json()['status'] == 'completed'
    assert processes[0].returncode == 0
    lyrics = client.get('/api/v1/lyrics').json()
    assert len(lyrics) == 1 and lyrics[0]['generation']['plugin_manifest_sha256'] == info['manifest_sha256']


def test_updating_disabled_plugin_does_not_enable_it(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    old = preview(client, manifest)
    added = add(client, manifest, old).json()
    disabled = client.post('/api/v1/text-plugin-registry/set-enabled', json={'plugin_id': old['plugin_id'],
        'enabled': False, 'expected_revision': added['revision'], 'confirmed': True}).json()
    value = json.loads(manifest.read_text()); value['version'] = '2.0.0'; manifest.write_text(json.dumps(value))
    new = preview(client, manifest)
    response = client.post('/api/v1/text-plugin-registry/update', json={'path': str(manifest),
        'plugin_id': new['plugin_id'], 'version': new['version'], 'manifest_sha256': new['manifest_sha256'],
        'expected_revision': disabled['revision'], 'confirmed': True})
    assert response.status_code == 200 and not response.json()['plugins'][0]['enabled']
    assert response.json()['plugins'][0]['available']
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'] == []


def test_registration_requires_confirmation_and_pins_files(setup_generation, tmp_path, monkeypatch, isolated_runtime):
    client, payload, database, article, _ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    request = {'path': str(manifest), 'plugin_id': info['plugin_id'], 'version': info['version'],
               'manifest_sha256': info['manifest_sha256'], 'expected_revision': None, 'confirmed': False}
    assert client.post('/api/v1/text-plugin-registry/add', json=request).status_code == 422
    assert not (tmp_path / plugin_registry.REGISTRY).exists()
    added = add(client, manifest, info)
    assert added.status_code == 200 and added.headers['cache-control'] == 'private, no-store'
    revision = added.json()['revision']
    assert added.json()['plugins'][0]['available'] is True
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'][0]['plugin_id'] == info['plugin_id']
    assert client.get('/api/v1/lyric-generations/plugin-status').json()['plugin_id'] == info['plugin_id']
    data = {key: item for key, item in payload.items() if key != 'endpoint'}
    data.update(model='demo-template', plugin_id=info['plugin_id'], plugin_version=info['version'],
                manifest_sha256=info['manifest_sha256'], confirm_plugin=True)
    result = client.post('/api/v1/lyric-generations/plugin', json=data)
    assert result.status_code == 200 and result.json()['status'] == 'completed'
    lyric = client.get('/api/v1/lyrics').json()[0]
    assert lyric['generation']['plugin_manifest_sha256'] == info['manifest_sha256']
    assert lyric['source']['article_revision_id'] == article['current_revision_id']

    code = manifest.parent / 'provider.py'
    code.write_text('raise SystemExit(1)')
    assert client.get('/api/v1/text-plugin-registry').json()['plugins'][0]['available'] is False
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'] == []
    assert client.get('/api/v1/lyric-generations/plugin-status').json()['configured'] is False
    data['request_key'] = str(uuid4())
    assert client.post('/api/v1/lyric-generations/plugin', json=data).status_code == 409
    assert remove(client, info, revision).status_code == 200
    assert manifest.is_file() and code.is_file()
    assert client.get('/api/v1/lyrics').json()[0]['generation']['plugin_id'] == info['plugin_id']


def test_changed_between_inspection_and_registration_is_refused(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    value = json.loads(manifest.read_text())
    value['version'] = '2.0.0'
    manifest.write_text(json.dumps(value))
    assert add(client, manifest, info).status_code == 409
    assert client.get('/api/v1/text-plugin-registry').json()['plugins'] == []
    assert not (tmp_path / plugin_registry.REGISTRY).exists()


def test_update_replaces_only_confirmed_identity_and_revision(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    old = preview(client, manifest)
    before = add(client, manifest, old).json()
    value = json.loads(manifest.read_text())
    value['version'] = '2.0.0'
    manifest.write_text(json.dumps(value))
    assert not client.get('/api/v1/text-plugin-registry').json()['plugins'][0]['available']
    new = preview(client, manifest)
    request = {'path': str(manifest), 'plugin_id': new['plugin_id'], 'version': new['version'],
               'manifest_sha256': new['manifest_sha256'], 'expected_revision': before['revision'], 'confirmed': True}
    url = '/api/v1/text-plugin-registry/update'
    assert client.post(url, json={**request, 'confirmed': False}).status_code == 422
    assert client.post(url, json={**request, 'expected_revision': str(uuid4())}).status_code == 409
    assert client.post(url, json={**request, 'manifest_sha256': old['manifest_sha256']}).status_code == 409
    assert client.get('/api/v1/text-plugin-registry').json()['plugins'][0]['manifest_sha256'] == old['manifest_sha256']
    updated = client.post(url, json=request)
    assert updated.status_code == 200 and updated.json()['revision'] != before['revision']
    assert updated.json()['plugins'][0]['manifest_sha256'] == new['manifest_sha256']
    assert updated.json()['plugins'][0]['available']
    assert client.post(url, json=request).status_code == 409
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'][0]['version'] == '2.0.0'


def test_inspection_and_registration_never_start_the_plugin(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    async def forbidden(*_args, **_kwargs):
        raise AssertionError('Inspection must not run code')
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec', forbidden)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    assert add(client, manifest, info).status_code == 200
    assert client.get('/api/v1/text-plugin-registry').json()['plugins'][0]['available'] is True


def test_removal_does_not_claim_to_stop_in_flight_generation(setup_generation, tmp_path, monkeypatch):
    from newsrs.llm_contract import ProviderResult
    client, payload, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    revision = add(client, manifest, info).json()['revision']
    entered, release = Event(), Event()
    async def delayed(_provider, _request):
        import asyncio
        entered.set()
        if not await asyncio.to_thread(release.wait, 10):
            raise RuntimeError('Test timed out')
        return ProviderResult('Výsledek zahájeného požadavku', 'test-model')
    monkeypatch.setattr('newsrs.lyric_generation.execute_provider', delayed)
    monkeypatch.setattr('newsrs.lyric_generation.runtime_available', lambda: True)
    data = {key: item for key, item in payload.items() if key != 'endpoint'}
    data.update(model='test-model', plugin_id=info['plugin_id'], plugin_version=info['version'],
                manifest_sha256=info['manifest_sha256'], confirm_plugin=True)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, '/api/v1/lyric-generations/plugin', json=data)
            assert entered.wait(10)
            assert remove(client, info, revision).status_code == 200
            assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'request_key': str(uuid4())}).status_code == 409
            release.set()
            response = pending.result(timeout=10)
        assert response.status_code == 200 and response.json()['status'] == 'completed'
        assert client.get('/api/v1/lyrics').json()[0]['generation']['plugin_id'] == info['plugin_id']
    finally:
        release.set()


def test_concurrent_changes_and_environment_identity_are_fenced(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: add(client, manifest, info), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    current = client.get('/api/v1/text-plugin-registry').json()
    assert len(current['plugins']) == 1
    assert remove(client, info, None).status_code == 409
    assert remove(client, info, current['revision']).status_code == 200
    current = client.get('/api/v1/text-plugin-registry').json()
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFEST', str(manifest))
    assert add(client, manifest, info, current['revision']).status_code == 409
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'][0]['plugin_id'] == info['plugin_id']


def test_registry_recovery_after_uncertain_write_and_backup_exclusion(setup_generation, tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup, restore_backup
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    info = preview(client, manifest)
    write = plugin_registry._write
    def write_then_fail(root, state):
        write(root, state)
        raise OSError('simulated failure after commit')
    monkeypatch.setattr(plugin_registry, '_write', write_then_fail)
    assert add(client, manifest, info).status_code == 409
    current = client.get('/api/v1/text-plugin-registry').json()
    assert current['plugins'][0]['plugin_id'] == info['plugin_id']
    monkeypatch.setattr(plugin_registry, '_write', write)
    archive = tmp_path / 'backup.zip'
    create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get('/api/v1/text-plugin-registry').json()['plugins'] == []
    assert client.get('/api/v1/lyric-generations/plugins').json()['plugins'] == []
    assert not (restored / plugin_registry.REGISTRY).exists()


def test_unsafe_registry_and_noncanonical_input_are_refused(setup_generation, tmp_path, monkeypatch):
    client, _, *_ = setup_generation
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS', raising=False)
    manifest = copy_plugin(tmp_path)
    assert client.post('/api/v1/text-plugin-registry/inspect', json={'path':'relative.json'}).status_code == 409
    assert client.post('/api/v1/text-plugin-registry/inspect', json={'path':str(manifest) + '\n'}).status_code == 409
    outside = tmp_path / 'unrelated'; outside.write_text('unchanged')
    (tmp_path / plugin_registry.REGISTRY).symlink_to(outside)
    assert client.get('/api/v1/text-plugin-registry').status_code == 409
    assert client.get('/api/v1/lyric-generations/plugins').json()['reason'] == 'invalid_configuration'
    assert outside.read_text() == 'unchanged'
    (tmp_path / plugin_registry.REGISTRY).unlink()
    registry = tmp_path / plugin_registry.REGISTRY
    registry.write_text('{"version":1,"version":1,"revision":"' + str(uuid4()) + '","plugins":[]}')
    registry.chmod(0o600)
    assert client.get('/api/v1/text-plugin-registry').status_code == 409
    registry.write_text(json.dumps({'version':1, 'revision':str(uuid4()), 'plugins':[]}))
    registry.chmod(0o644)
    assert client.get('/api/v1/text-plugin-registry').status_code == 409
