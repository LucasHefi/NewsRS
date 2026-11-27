"""Configure two real DEBs in a private root with installed dependency records."""

import json
from pathlib import Path
import subprocess


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=90).stdout


assert Path.home() == Path('/tmp') and not Path('/home/jolanda').exists()
assert not Path('/var/lib/dpkg/status').exists()
root = Path('/tmp/newsrs-dpkg-root')
database = root / 'var/lib/dpkg'
database.mkdir(parents=True)
status = Path('/probe/dependencies.status').read_text()
assert 'Package: newsrs-prototype' not in status
(database / 'status').write_text(status)
data = root / 'home/test/.local/share/newsrs'
data.mkdir(parents=True)
marker = data / 'synthetic-data'
marker.write_bytes(b'local installation smoke')
binary = root / 'usr/bin/newsrs-prototype'


def dpkg(*command):
    return run('/usr/bin/dpkg', '--root=' + str(root), '--log=/tmp/newsrs-dpkg.log', *command)


def installed_version():
    state, version = run(
        '/usr/bin/dpkg-query', '--admindir=' + str(database), '-W',
        '-f=${db:Status-Abbrev}|${Version}', 'newsrs-prototype',
    ).split('|')
    assert state.strip() == 'ii', state
    assert binary.is_file() and marker.read_bytes() == b'local installation smoke'
    return version


assert not binary.exists()
dpkg('--install', '/probe/old.deb')
older = installed_version()
dpkg('--install', '/probe/new.deb')
newer = installed_version()
dpkg('--purge', 'newsrs-prototype')
assert not binary.exists() and marker.read_bytes() == b'local installation smoke'
print(json.dumps({'ok': True, 'old_configured_version': older, 'new_configured_version': newer,
                  'purged': True, 'synthetic_data_retained': True, 'dependencies_from_host_status': True}))
