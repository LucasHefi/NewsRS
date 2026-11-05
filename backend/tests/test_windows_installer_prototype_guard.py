"""Platform guards for the internal Windows packaging tools."""
from pathlib import Path
import importlib.util
import os
import subprocess
import sys

import pytest


def windows_launcher():
    path = Path(__file__).resolve().parents[2] / 'packaging/windows/launch.py'
    spec = importlib.util.spec_from_file_location('newsrs_windows_launch_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the non-Windows guard')
def test_builder_and_launcher_refuse_other_platforms_without_creating_stage(tmp_path):
    root=Path(__file__).resolve().parents[2]
    stage=tmp_path/'stage'
    built=subprocess.run([sys.executable,str(root/'tools/build_windows_prototype.py'),'--stage',str(stage)],capture_output=True,text=True,timeout=10)
    assert built.returncode!=0 and not stage.exists()
    launched=subprocess.run([sys.executable,str(root/'packaging/windows/launch.py')],capture_output=True,text=True,timeout=10)
    assert launched.returncode!=0 and not list(tmp_path.iterdir())
    probe=subprocess.run([sys.executable,str(root/'tools/probes/windows_directory_flush.py')],capture_output=True,text=True,timeout=10)
    assert probe.returncode!=0 and not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the non-Windows guard')
def test_windows_file_primitive_refuses_other_platforms(tmp_path):
    from newsrs.windows_files import create_new_regular_file, create_private_directory, flush_directory, hold_directory, open_existing_regular_file
    with pytest.raises(OSError, match='another platform'):
        create_new_regular_file(tmp_path / 'archive-item')
    with pytest.raises(OSError, match='another platform'):
        with hold_directory(tmp_path):
            pytest.fail('Directory should not be held')
    with pytest.raises(OSError, match='another platform'):
        create_private_directory(tmp_path / 'private')
    with pytest.raises(OSError, match='another platform'):
        open_existing_regular_file(tmp_path / 'archive-item')
    with pytest.raises(OSError, match='another platform'):
        flush_directory(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the non-Windows guard')
def test_windows_process_job_and_probe_refuse_other_platforms(tmp_path):
    from newsrs.windows_process_job import WindowsProcessJob
    with pytest.raises(OSError, match='another platform'):
        WindowsProcessJob()
    root=Path(__file__).resolve().parents[2]
    result=subprocess.run([sys.executable,str(root/'tools/probes/windows_job_lifetime.py')],capture_output=True,text=True,timeout=10)
    assert result.returncode != 0 and not list(tmp_path.iterdir())
    result=subprocess.run([sys.executable,str(root/'tools/probes/windows_unix_agent.py')],capture_output=True,text=True,timeout=10)
    assert result.returncode != 0 and not list(tmp_path.iterdir())


def test_windows_directory_chain_rejects_escape_before_opening(tmp_path, monkeypatch):
    from newsrs import windows_files
    monkeypatch.setattr(windows_files, 'hold_directory', lambda _path: pytest.fail('No directory should be opened'))
    root = tmp_path / 'root'
    for target in (tmp_path / 'outside', root / '..' / 'outside'):
        with pytest.raises(OSError):
            with windows_files.hold_directory_tree(root, target):
                pytest.fail('Outside directory should not be held')


def test_first_database_is_complete_before_publication(tmp_path):
    from newsrs.local_ui import check_database
    target = tmp_path / 'newsrs.sqlite3'
    windows_launcher().initialize_database(target)
    check_database(target)
    assert not list(tmp_path.glob('.newsrs-init-*'))


def test_failed_initialization_does_not_leave_database(tmp_path, monkeypatch):
    from newsrs.local_ui_error import LocalUIError
    import newsrs.migrate
    def fail(candidate):
        candidate.write_bytes(b'partial')
        raise RuntimeError('simulated migration failure')
    with monkeypatch.context() as patch:
        patch.setattr(newsrs.migrate, 'upgrade_database', fail)
        with pytest.raises(LocalUIError, match='nepodařilo připravit'):
            windows_launcher().initialize_database(tmp_path / 'newsrs.sqlite3')
    assert not list(tmp_path.iterdir())
    windows_launcher().initialize_database(tmp_path / 'newsrs.sqlite3')
    from newsrs.local_ui import check_database
    check_database(tmp_path / 'newsrs.sqlite3')


def test_database_created_during_initialization_is_never_replaced(tmp_path, monkeypatch):
    from newsrs.local_ui_error import LocalUIError
    launcher = windows_launcher()
    target = tmp_path / 'newsrs.sqlite3'
    original_link = os.link
    def race(source, destination):
        target.write_bytes(b'existing data')
        return original_link(source, destination)
    monkeypatch.setattr(launcher.os, 'link', race)
    with pytest.raises(LocalUIError, match='mezitím vznikla'):
        launcher.initialize_database(target)
    assert target.read_bytes() == b'existing data'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['newsrs.sqlite3']


def test_new_restore_selection_prevents_database_publication(tmp_path, monkeypatch):
    from newsrs.dataset_selection import MARKER
    from newsrs.local_ui_error import LocalUIError
    import newsrs.local_ui
    original_check = newsrs.local_ui.check_database
    def select_other_data(candidate):
        original_check(candidate)
        (tmp_path / MARKER).write_text('new selection')
    monkeypatch.setattr(newsrs.local_ui, 'check_database', select_other_data)
    with pytest.raises(LocalUIError, match='Výběr dat se mezitím změnil'):
        windows_launcher().initialize_database(tmp_path / 'newsrs.sqlite3')
    assert not (tmp_path / 'newsrs.sqlite3').exists()
    assert (tmp_path / MARKER).read_text() == 'new selection'
    assert not list(tmp_path.glob('.newsrs-init-*'))


def test_cooperative_job_releases_only_after_assignment_and_cleans_up(monkeypatch):
    from newsrs import windows_process_job
    from io import BytesIO

    events = []

    class Input(BytesIO):
        def write(self, data):
            events.append(('release', data))
            return super().write(data)

    class Child:
        def __init__(self):
            self.stdin = Input(); self.stdout = None; self.stderr = None; self.dead = False
        def poll(self): return 0 if self.dead else None
        def kill(self): events.append(('kill',)); self.dead = True
        def wait(self, timeout): events.append(('wait', timeout)); return 0

    job = windows_process_job.WindowsProcessJob.__new__(windows_process_job.WindowsProcessJob)
    job._handle = object()
    children = []
    def spawn(*_args, **options):
        assert options['stdin'] == subprocess.PIPE
        child = Child(); children.append(child); events.append(('spawn',)); return child
    monkeypatch.setattr(windows_process_job.subprocess, 'Popen', spawn)
    def assigned(_child): events.append(('assign',))
    job.assign = assigned
    assert job.start_cooperative(['cooperative']) is children[0]
    assert events == [('spawn',), ('assign',), ('release', b'start\n')]
    events.clear()
    def refused(_child): events.append(('assign',)); raise OSError('assignment refused')
    job.assign = refused
    with pytest.raises(OSError, match='assignment refused'):
        job.start_cooperative(['cooperative'])
    assert events == [('spawn',), ('assign',), ('kill',), ('wait', 5)]
    assert children[-1].stdin.closed
    events.clear()
    job.assign = assigned
    class BrokenInput(Input):
        def write(self, _data): raise BrokenPipeError('launcher exited')
    def spawn_broken(*_args, **_options):
        child = Child(); child.stdin = BrokenInput(); children.append(child); events.append(('spawn',)); return child
    monkeypatch.setattr(windows_process_job.subprocess, 'Popen', spawn_broken)
    with pytest.raises(BrokenPipeError):
        job.start_cooperative(['cooperative'])
    assert events == [('spawn',), ('assign',), ('kill',), ('wait', 5)]
    assert children[-1].stdin.closed
    with pytest.raises(ValueError):
        job.start_cooperative(['cooperative'], text=True)
    job._handle = None
    with pytest.raises(OSError):
        job.start_cooperative(['cooperative'])
