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
