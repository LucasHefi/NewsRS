from previous_schema import remove_feed_assignment_schema

from contextlib import nullcontext
import fcntl
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4
import zipfile

import pytest

from newsrs import backup_bundle, desktop_launcher, desktop_upgrade
from newsrs.app_lock import desktop_lock
from newsrs.local_ui import LocalUIError, check_database
from newsrs.llm_contract import ProviderResult
from test_job_queue import fixture_queue
from test_lyric_generation import setup_generation
from test_playlist import make_track


def previous_database(tmp_path, monkeypatch, with_audio=False, with_active_job=False):
    path, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    track_id = make_track(tmp_path, queue, spec, 'pre-upgrade-track') if with_audio else None
    if with_active_job:
        queue.enqueue(str(uuid4()), spec)
        assert queue.claim(lease_seconds=30)
    engine.dispose()
    with sqlite3.connect(path) as db:
        remove_feed_assignment_schema(db)
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0024_feed_conflict_records'")
    return path, track_id


def read_revision(path):
    with sqlite3.connect(path) as db:
        return db.execute('SELECT version_num FROM alembic_version').fetchone()[0]


def test_declined_upgrade_does_not_change_database_or_create_backup(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: False)
    monkeypatch.setattr(desktop_upgrade, 'progress_dialog', lambda: pytest.fail('Unexpected progress dialog'))
    with desktop_lock(path):
        assert not desktop_launcher.prepare_database(path, allow_upgrade=True)
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not (tmp_path / 'backups').exists()


def test_confirmed_upgrade_restores_backup_before_migrating(tmp_path, monkeypatch):
    path, track = previous_database(tmp_path, monkeypatch, with_audio=True)
    dialogs = []
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda kind, *a, **kw: dialogs.append(kind) or True)
    monkeypatch.setattr(desktop_upgrade, 'progress_dialog', nullcontext)
    original = backup_bundle.create_backup
    writes_blocked = []

    def confirm_write_lock(root, destination, *, source_schema=None):
        with sqlite3.connect(path, timeout=.1) as db:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                db.execute("UPDATE feeds SET title='unexpected change'")
        writes_blocked.append(True)
        return original(root, destination, source_schema=source_schema)

    monkeypatch.setattr(backup_bundle, 'create_backup', confirm_write_lock)
    with desktop_lock(path):
        assert desktop_launcher.prepare_database(path, allow_upgrade=True)
    check_database(path)
    assert dialogs == ['question', 'info'] and writes_blocked == [True]
    archives = list((tmp_path / 'backups').glob('*.zip'))
    assert len(archives) == 1 and archives[0].stat().st_mode & 0o077 == 0
    with zipfile.ZipFile(archives[0]) as archive:
        assert f'music-artifacts/{track}.wav' in archive.namelist()
    restored = tmp_path / 'separate-restore'
    backup_bundle.restore_backup(archives[0], restored)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT id FROM music_artifacts').fetchall() == [(track,)]
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT id FROM music_artifacts').fetchall() == [(track,)]
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)


def test_failed_backup_verification_keeps_original_and_archive(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    monkeypatch.setattr(backup_bundle, 'restore_backup',
                        lambda *args, **kwargs: (_ for _ in ()).throw(backup_bundle.BackupError('synthetic failure')))
    with desktop_lock(path), pytest.raises(LocalUIError, match='Zálohu nebo aktualizaci'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert len(list((tmp_path / 'backups').glob('*.zip'))) == 1


def test_failed_migration_rolls_back_and_retains_verified_backup(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)

    def fail(connection):
        connection.exec_driver_sql('ALTER TABLE feeds ADD COLUMN deliberate_failure INTEGER')
        raise RuntimeError('synthetic failure')

    monkeypatch.setattr(desktop_upgrade, 'upgrade_on_connection', fail)
    with desktop_lock(path), pytest.raises(LocalUIError, match='Zálohu nebo aktualizaci'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    with sqlite3.connect(path) as db:
        assert 'deliberate_failure' not in {column[1] for column in db.execute('PRAGMA table_info(feeds)')}
    archives = list((tmp_path / 'backups').glob('*.zip'))
    assert len(archives) == 1
    backup_bundle.restore_backup(archives[0], tmp_path / 'restored-after-error')


@pytest.mark.parametrize('name', ['.music-watch.lock', '.music-worker.lock'])
def test_active_music_process_prevents_upgrade(tmp_path, monkeypatch, name):
    path, _ = previous_database(tmp_path, monkeypatch)
    fd = os.open(tmp_path / name, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with desktop_lock(path), pytest.raises(LocalUIError, match='ukončete hudební proces'):
            desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    finally:
        os.close(fd)
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not (tmp_path / 'backups').exists()


def test_active_playback_prevents_upgrade(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    with sqlite3.connect(path) as db:
        db.execute('INSERT INTO playlist_playback_lease (id,token_hash,expires_unix) VALUES (1,?,?)',
                   ('a' * 64, time.time() + 60))
    with desktop_lock(path), pytest.raises(LocalUIError, match='zastavte přehrávání'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not (tmp_path / 'backups').exists()


def test_unexpired_music_job_prevents_upgrade(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch, with_active_job=True)
    with desktop_lock(path), pytest.raises(LocalUIError, match='ukončete rozpracované generování'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not (tmp_path / 'backups').exists()


def test_active_lyric_generation_prevents_upgrade(setup_generation, monkeypatch):
    client, payload, path, _, _ = setup_generation
    class Provider:
        async def generate(self, request):
            return ProviderResult('Zkušební sloka', 'model')
    monkeypatch.setattr('newsrs.lyric_generation.make_provider', lambda _: Provider())
    assert client.post('/api/v1/lyric-generations', json=payload).json()['status'] == 'completed'
    with sqlite3.connect(path) as db:
        db.execute("UPDATE lyric_generations SET status='running', document_id=NULL")
        remove_feed_assignment_schema(db)
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0024_feed_conflict_records'")
    with desktop_lock(path), pytest.raises(LocalUIError, match='generování textu'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not (path.parent / 'backups').exists()


def test_expired_job_does_not_permanently_block_upgrade(tmp_path, monkeypatch):
    from newsrs.music_recovery import recover_if_idle
    path, _ = previous_database(tmp_path, monkeypatch, with_active_job=True)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE generation_jobs SET lease_until='2000-01-01T00:00:00.000000Z' WHERE status='running'")
    with desktop_lock(path):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert recover_if_idle() == 1
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT status FROM generation_jobs").fetchone() == ('interrupted',)


def test_symlinked_backup_directory_is_rejected(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    outside = tmp_path / 'elsewhere'
    outside.mkdir(mode=0o700)
    (tmp_path / 'backups').symlink_to(outside, target_is_directory=True)
    with desktop_lock(path), pytest.raises(LocalUIError):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not list(outside.iterdir())


def test_insufficient_backup_space_never_starts_migration(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    monkeypatch.setattr(backup_bundle, '_require_space',
                        lambda *args: (_ for _ in ()).throw(backup_bundle.BackupError('no space')))
    with desktop_lock(path), pytest.raises(LocalUIError, match='nepodařilo dokončit'):
        desktop_upgrade.upgrade_with_backup(path, '0024_feed_conflict_records')
    assert read_revision(path) == '0024_feed_conflict_records'
    assert not list((tmp_path / 'backups').glob('*.zip'))


def test_unknown_schema_is_not_offered_for_upgrade(tmp_path, monkeypatch):
    path, _ = previous_database(tmp_path, monkeypatch)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE alembic_version SET version_num='future_unknown'")
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: pytest.fail('Unexpected prompt'))
    with desktop_lock(path), pytest.raises(LocalUIError, match='nelze bezpečně aktualizovat'):
        desktop_launcher.prepare_database(path, allow_upgrade=True)
    assert read_revision(path) == 'future_unknown'
