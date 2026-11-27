#!/usr/bin/env python3
"""Install the NewsRS Flatpak audio helper into the current Linux user account."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipapp


PROJECT = Path(__file__).resolve().parents[1]
MODULES = ('__init__', 'linux_pulse', 'linux_audio_devices', 'linux_audio_bridge', 'linux_audio_helper')


def install(home: Path, config: Path) -> None:
    library = home / '.local/lib/newsrs-audio'
    units = config / 'systemd/user'
    library.mkdir(parents=True, exist_ok=True)
    units.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=library) as temporary:
        staging = Path(temporary)
        package = staging / 'src/newsrs'
        package.mkdir(parents=True)
        for module in MODULES:
            name = f'{module}.py'
            shutil.copyfile(PROJECT / 'backend/newsrs' / name, package / name)
        archive = staging / 'helper.pyz'
        zipapp.create_archive(package.parent, archive, main='newsrs.linux_audio_helper:main')
        archive.replace(library / 'helper.pyz')
    with tempfile.TemporaryDirectory(dir=units) as temporary:
        for unit in ('newsrs-audio.socket', 'newsrs-audio.service'):
            staged = Path(temporary) / unit
            shutil.copyfile(PROJECT / 'packaging/linux' / unit, staged)
            staged.replace(units / unit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-start', action='store_true', help='Install files without contacting systemd.')
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Spusťte instalaci pod účtem uživatele bez sudo.')
    home = Path.home()
    install(home, Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config'))
    if not args.no_start:
        for command in (('daemon-reload',), ('enable', '--now', 'newsrs-audio.socket'),
                        ('try-restart', 'newsrs-audio.service')):
            subprocess.run(['systemctl', '--user', *command], check=True)


if __name__ == '__main__':
    main()
