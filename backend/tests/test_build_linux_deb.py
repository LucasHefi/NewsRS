import importlib.util
from pathlib import Path
import platform
import subprocess
import sys

import pytest

def supports_builder():
    if sys.platform != 'linux' or sys.version_info[:2] != (3, 14) or platform.machine() != 'x86_64':
        return False
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return False
    return release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '26.04'


supported_builder = supports_builder()
pytestmark = pytest.mark.skipif(not supported_builder, reason='DEB prototype targets Ubuntu 26.04 amd64 with Python 3.14')


@pytest.fixture
def builder():
    path = Path(__file__).resolve().parents[2] / 'tools/build_linux_deb.py'
    spec = importlib.util.spec_from_file_location('newsrs_deb_builder', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_builder_refuses_existing_output_before_installing_anything(builder, tmp_path, monkeypatch):
    wheels = tmp_path / 'wheels'
    wheels.mkdir()
    output = tmp_path / 'existing.deb'
    output.write_bytes(b'leave intact')
    monkeypatch.setattr(builder.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process started'))
    with pytest.raises(ValueError, match='Výstup už existuje'):
        builder.build(wheels, output, '0.0.0~prototype20261104.6')
    assert output.read_bytes() == b'leave intact'


def test_source_tree_rejects_symlink_outside_package(builder, tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    secret = tmp_path / 'private.txt'
    secret.write_text('private')
    (source / 'link').symlink_to(secret)
    with pytest.raises(ValueError, match='nepovolený typ souboru'):
        builder.safe_tree(source)


def test_builder_rejects_other_operating_system_before_installing(builder, tmp_path, monkeypatch):
    monkeypatch.setattr(builder.platform, 'freedesktop_os_release', lambda: {'ID': 'ubuntu', 'VERSION_ID': '24.04'})
    monkeypatch.setattr(builder.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process started'))
    with pytest.raises(ValueError, match='Ubuntu 26.04'):
        builder.build(tmp_path, tmp_path / 'result.deb', '0.0.0~prototype20261104.6')
    assert not (tmp_path / 'result.deb').exists()


def test_launcher_does_not_initialize_for_unknown_command(builder, tmp_path):
    launcher = tmp_path / 'newsrs-prototype'
    launcher.write_text(builder.LAUNCHER)
    launcher.chmod(0o755)
    result = subprocess.run([str(launcher), 'unknown'], capture_output=True, text=True, timeout=5,
                            env={'NEWSRS_DATA_DIR': str(tmp_path / 'data'), 'PATH': '/usr/bin:/bin'})
    assert result.returncode == 2 and 'Použití' in result.stderr
    assert not (tmp_path / 'data').exists()


@pytest.mark.parametrize('arguments', [['serve', '--web-dir', '/tmp'], ['serve', '--access-file'],
                                       ['serve', '--access-file', '/tmp/access', '--web-dir', '/tmp']])
def test_launcher_rejects_unexpected_serve_arguments(builder, tmp_path, arguments):
    launcher = tmp_path / 'newsrs-prototype'
    launcher.write_text(builder.LAUNCHER)
    launcher.chmod(0o755)
    result = subprocess.run([str(launcher), *arguments], capture_output=True, text=True, timeout=5,
                            env={'NEWSRS_DATA_DIR': str(tmp_path / 'data'), 'PATH': '/usr/bin:/bin'})
    assert result.returncode == 2 and 'Použití' in result.stderr
    assert not (tmp_path / 'data').exists()


@pytest.mark.parametrize('version', ['', '1.0.0', '0.0.0~prototype20261104.0',
    '0.0.0~prototype20261304.1', '0.0.0~prototype20261104.01',
    '0.0.0~prototype20261104.1\nDepends: malicious'])
def test_builder_rejects_invalid_version_before_installing(builder, tmp_path, monkeypatch, version):
    monkeypatch.setattr(builder.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process started'))
    with pytest.raises(ValueError, match='verz|Datum'):
        builder.build(tmp_path, tmp_path / 'result.deb', version)
    assert not (tmp_path / 'result.deb').exists()


def test_explicit_prototype_versions_are_ordered_by_dpkg(builder):
    old = builder.prototype_version('0.0.0~prototype20261103.42')
    new = builder.prototype_version('0.0.0~prototype20261104.6')
    assert subprocess.run(['dpkg', '--compare-versions', new, 'gt', old]).returncode == 0
    assert subprocess.run(['dpkg', '--compare-versions',
                           builder.prototype_version('0.0.0~prototype20261104.10'), 'gt', new]).returncode == 0


def test_builder_requires_an_explicit_version_before_creating_output(tmp_path):
    script = Path(__file__).resolve().parents[2] / 'tools/build_linux_deb.py'
    output = tmp_path / 'result.deb'
    result = subprocess.run([sys.executable, str(script), '--wheelhouse', str(tmp_path), '--output', str(output)],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and '--version' in result.stderr
    assert not output.exists()
