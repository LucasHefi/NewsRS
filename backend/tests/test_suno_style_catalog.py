from sqlalchemy import create_engine, text
from alembic import command
from alembic.config import Config
from pathlib import Path

import newsrs.migrate

from newsrs.migrate import upgrade_database
from newsrs.music_styles import StyleContent
from newsrs.suno_style_catalog import CATALOG


def test_catalog_migration_preserves_existing_styles(tmp_path):
    database = tmp_path / 'catalog.sqlite3'
    config = Config()
    config.set_main_option('script_location', str(Path(newsrs.migrate.__file__).parent / 'migrations'))
    engine = create_engine(f'sqlite:///{database}')
    with engine.begin() as db:
        config.attributes['connection'] = db
        command.upgrade(config, '0122_track_audio_purge')
        db.execute(text("INSERT INTO music_styles (id, created_at) VALUES ('existing', 'now')"))
        db.execute(text("""INSERT INTO music_style_revisions
            (id, style_id, sequence, name, description, instruction, enabled, created_at)
            VALUES ('existing-revision', 'existing', 1, 'Mine', '', 'My prompt', 1, 'now')"""))
    upgrade_database(database)
    with engine.begin() as db:
        rows = db.execute(text("SELECT name, description, instruction FROM music_style_revisions WHERE style_id != 'existing' ORDER BY rowid")).all()
        assert len(rows) == len(CATALOG) == 597
        assert [(r.name, r.description, r.instruction) for r in rows] == [
            (item['name'], item['description'], item['instruction']) for item in CATALOG]
        for item in CATALOG:
            StyleContent(**item)
        assert db.execute(text("SELECT instruction FROM music_style_revisions WHERE id = 'existing-revision'")).scalar_one() == 'My prompt'
    upgrade_database(database)
    with engine.connect() as db:
        assert db.execute(text('SELECT count(*) FROM music_styles')).scalar_one() == 598
    engine.dispose()


def test_downgrade_removes_only_unused_seeded_styles(tmp_path):
    database = tmp_path / 'catalog-downgrade.sqlite3'
    upgrade_database(database)
    config = Config()
    config.set_main_option('script_location', str(Path(newsrs.migrate.__file__).parent / 'migrations'))
    engine = create_engine(f'sqlite:///{database}')
    with engine.begin() as db:
        config.attributes['connection'] = db
        command.downgrade(config, '0122_track_audio_purge')
        assert db.execute(text('SELECT count(*) FROM music_styles')).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM sqlite_master WHERE name='suno_style_catalog_seeded'")).scalar_one() == 0
    engine.dispose()


def test_downgrade_preserves_catalog_customizations(tmp_path):
    database = tmp_path / 'catalog-customized.sqlite3'
    upgrade_database(database)
    config = Config()
    config.set_main_option('script_location', str(Path(newsrs.migrate.__file__).parent / 'migrations'))
    engine = create_engine(f'sqlite:///{database}')
    with engine.begin() as db:
        config.attributes['connection'] = db
        style_id, style_revision_id = db.execute(text('''
            SELECT s.style_id, r.id FROM suno_style_catalog_seeded AS s
            JOIN music_style_revisions AS r ON r.style_id = s.style_id LIMIT 1
        ''')).one()
        db.execute(text('''INSERT INTO music_style_revisions
            (id, style_id, sequence, name, description, instruction, enabled, created_at)
            VALUES ('custom-revision', :style_id, 2, 'Customized', '', 'Changed prompt', 1, 'now')'''),
            {'style_id': style_id})
        try:
            command.downgrade(config, '0122_track_audio_purge')
        except RuntimeError as error:
            assert 'customized Suno catalog entries' in str(error)
        else:
            raise AssertionError('Downgrade discarded a customized catalog entry')
        assert db.execute(text('SELECT count(*) FROM music_style_revisions WHERE id=:id'),
                          {'id': style_revision_id}).scalar_one() == 1
        assert db.execute(text('SELECT count(*) FROM music_style_revisions WHERE id=\'custom-revision\'')).scalar_one() == 1
    engine.dispose()
