import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

APP = 'io.github.LucasHefi.NewsRS'
repo = Path.cwd()
old, new = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
with TemporaryDirectory(prefix='newsrs-flatpak-upgrade-') as tmp:
    root = Path(tmp)
    folders = {}
    for name in ('home', 'data', 'config', 'cache', 'runtime', 'installation'):
        folder = folders[name] = root / name
        folder.mkdir(mode=0o700)
    env = {'HOME': str(folders['home']), 'XDG_DATA_HOME': str(folders['data']),
           'XDG_CONFIG_HOME': str(folders['config']), 'XDG_CACHE_HOME': str(folders['cache']),
           'XDG_RUNTIME_DIR': str(folders['runtime']), 'FLATPAK_USER_DIR': str(folders['installation']),
           'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent', 'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}
    def flatpak(*args):
        proc = subprocess.run(['flatpak',*args],env=env,text=True,capture_output=True,timeout=90)
        if proc.returncode:
            raise RuntimeError(proc.stderr.strip())
        return proc.stdout.strip()
    install = ('install','--user','--bundle','--noninteractive','--no-deps','--no-related','-y')
    flatpak(*install, str(old))
    before = flatpak('info','--user','--show-commit',APP,'prototype')
    database_env = ('run','--user','--branch=prototype','--no-session-bus','--unshare=network','--nodevice=all',
                    '--nosocket=wayland','--nosocket=x11','--nosocket=fallback-x11',
                    '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP)
    initialize = """
from newsrs.migrate import upgrade_database
from newsrs.db import default_database_path
import sqlite3
path=default_database_path()
upgrade_database(path)
with sqlite3.connect(path) as con:
    con.execute('CREATE TABLE newsrs_upgrade_test_marker (value TEXT NOT NULL)')
    con.execute('INSERT INTO newsrs_upgrade_test_marker VALUES (?)', ('synthetic',))
    con.commit()
    assert con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]==0
    print(con.execute('SELECT version_num FROM alembic_version').fetchone()[0])
print(path)
"""
    old_schema, old_db=flatpak(*database_env,'-c',initialize).splitlines()
    print(json.dumps({'old_db_path':old_db,'old_db_on_host':Path(old_db).is_file(),'old_schema':old_schema}),flush=True)
    flatpak(*install,'--or-update',str(new))
    after=flatpak('info','--user','--show-commit',APP,'prototype')
    assert before!=after
    read_marker = """
from newsrs.migrate import upgrade_database
from newsrs.db import default_database_path
import sqlite3
path=default_database_path()
print(path, file=__import__('sys').stderr)
upgrade_database(path)
with sqlite3.connect(path) as con:
    assert con.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    print(con.execute('SELECT value FROM newsrs_upgrade_test_marker').fetchone()[0])
    print(con.execute('SELECT version_num FROM alembic_version').fetchone()[0])
print(path)
"""
    marker, schema, db_path = flatpak(*database_env,'-c',read_marker).splitlines()
    assert marker=='synthetic'
    path=Path(flatpak('info','--user','--show-location',APP,'prototype')).resolve()
    assert path.is_relative_to(folders['installation'])
    docs=path/'files/share/doc/newsrs-prototype'
    for name in ('LICENSE','NOTICE'):
        assert (docs/name).read_bytes()==(repo/name).read_bytes()
    flatpak('uninstall','--user','--noninteractive','-y',APP+'//prototype')
    assert Path(db_path).is_relative_to(root) and Path(db_path).is_file()
    print(json.dumps({'ok':True,'old_sha256':hashlib.sha256(old.read_bytes()).hexdigest(),
        'new_sha256':hashlib.sha256(new.read_bytes()).hexdigest(),'old_commit':before,'new_commit':after,
        'old_schema':old_schema,'new_schema':schema,'migrated_database_integrity_ok':True,'data_persisted':True,
        'license_and_notice_match':True,'uninstalled_disposable_app':True,'data_retained_after_uninstall':True}))
