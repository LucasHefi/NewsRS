#!/usr/bin/env python3
"""Build a local-only Ubuntu 26.04 amd64 DEB prototype from an offline wheelhouse.

No system installation, migration, model download or release is performed.
Original NewsRS source is MPL-2.0; third-party distribution review remains open.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from xml.etree import ElementTree


PROJECT = Path(__file__).resolve().parents[1]
CONTROL = '''Package: newsrs-prototype
Version: {version}
Section: utils
Priority: optional
Architecture: amd64
Maintainer: NewsRS local prototype <newsrs@invalid>
Depends: python3.14 (>= 3.14), libc6 (>= 2.43), libstdc++6, libpulse0, libsndfile1, zenity, xdg-utils, openssh-client
Description: Local NewsRS prototype for Ubuntu 26.04 amd64
 Browser interface and backend, for local testing only.
 Original NewsRS source: MPL-2.0; third-party redistribution review remains open.
'''
LAUNCHER = '''#!/bin/sh
set -eu
command_name=${1:-}
case "$command_name" in
  init|serve|desktop|flatpak-worker|connect|access-setup) shift ;;
  *) printf '%s\\n' 'Použití: newsrs-prototype init | serve | desktop | flatpak-worker | connect | access-setup' >&2; exit 2 ;;
esac
if [ "$command_name" != flatpak-worker ] && [ "$command_name" != connect ] && [ "$command_name" != serve ] && [ "$command_name" != access-setup ] && [ "$#" -ne 0 ]; then
  printf '%s\\n' 'Tento prototyp nepřijímá další argumenty.' >&2
  exit 2
fi
if [ "$command_name" = serve ] && [ "$#" -ne 0 ]; then
  if [ "$#" -ne 2 ] || [ "$1" != '--access-file' ]; then
    printf '%s\\n' 'Použití: newsrs-prototype serve [--access-file /úplná/cesta]' >&2
    exit 2
  fi
fi
bin_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
prefix=$(dirname -- "$bin_dir")
export PYTHONPATH="$prefix/lib/newsrs-prototype/python"
export PYTHONNOUSERSITE=1
export PYTHONUTF8=1
if [ "$command_name" = init ]; then
  exec /usr/bin/python3.14 -s -m newsrs.migrate
fi
if [ "$command_name" = desktop ]; then
  exec /usr/bin/python3.14 -s -m newsrs.desktop_launcher --web-dir "$prefix/share/newsrs-prototype/web"
fi
if [ "$command_name" = flatpak-worker ]; then
  exec /usr/bin/python3.14 -s -m newsrs.flatpak_worker_launcher "$@"
fi
if [ "$command_name" = connect ]; then
  exec /usr/bin/python3.14 -s -m newsrs.ssh_tunnel "$@"
fi
if [ "$command_name" = access-setup ]; then
  exec /usr/bin/python3.14 -s -m newsrs.local_access "$@"
fi
exec /usr/bin/python3.14 -s -m newsrs.local_ui --web-dir "$prefix/share/newsrs-prototype/web" "$@"
'''
DESKTOP_ENTRY = '''[Desktop Entry]
Type=Application
Name=NewsRS (prototyp)
Comment=Místní aplikace pro zprávy, hudbu a vysílání
Exec=/usr/bin/newsrs-prototype desktop
Icon=applications-multimedia
Terminal=false
Categories=AudioVideo;Audio;
'''
WORKER_DESKTOP_ENTRY = '''[Desktop Entry]
Type=Application
Name=NewsRS – hudební proces pro Flatpak
Comment=Spustit samostatný hudební proces pro Flatpak NewsRS
Exec=/usr/bin/newsrs-prototype flatpak-worker
Icon=applications-multimedia
Terminal=false
Categories=AudioVideo;Audio;
'''
TAURI = PROJECT / 'src-tauri'
TAURI_METAINFO = PROJECT / 'packaging/linux/cz.newsrs.desktop.metainfo.xml'
TAURI_DESKTOP_ENTRY = '''[Desktop Entry]
Type=Application
Name=NewsRS
Comment=Místní studio pro zprávy, hudbu a vysílání přes OBS
Exec=/usr/bin/newsrs-desktop desktop
Icon=cz.newsrs.desktop
StartupWMClass=Newsrs-window
Terminal=false
Categories=AudioVideo;Audio;
Keywords=RSS;Hudba;OBS;Playlist;
'''
NOTICE = '''NewsRS local package prototype; original NewsRS source is licensed MPL-2.0.
Not a release. Do not redistribute this prototype until applicable rights,
third-party license terms and package completeness have been reviewed.
Third-party distribution metadata and included license files are in the
corresponding *.dist-info directories under /usr/lib/newsrs-prototype/python.
Frontend dependency license files and lockfiles are included in this directory.
Model weights, music engines and user data are not included.
'''
FRONTEND_LIBRARIES = ('react', 'react-dom', 'scheduler', 'lucide-react')


def safe_tree(root: Path) -> None:
    """Do not follow symlinks or copy devices, sockets or FIFOs into a package."""
    if not root.is_dir() or root.is_symlink():
        raise ValueError('Vstupní složka není běžný adresář.')
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(current) / name
            mode = path.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ValueError(f'Vstup obsahuje nepovolený typ souboru: {path}')


def prototype_version(value: str) -> str:
    """Require an explicit, sortable prototype version and reject control text."""
    if not isinstance(value, str):
        raise ValueError('Zadejte verzi prototypu ve tvaru 0.0.0~prototypeRRRRMMDD.N.')
    match = re.fullmatch(r'0\.0\.0~prototype([0-9]{8})\.([1-9][0-9]{0,5})', value, re.ASCII)
    if match is None:
        raise ValueError('Zadejte verzi prototypu ve tvaru 0.0.0~prototypeRRRRMMDD.N.')
    try:
        datetime.strptime(match.group(1), '%Y%m%d')
    except ValueError:
        raise ValueError('Datum ve verzi prototypu není platné.') from None
    return value


def build(wheelhouse: Path, output: Path, version: str | None, *, tauri: bool = False) -> None:
    if tauri:
        if version is not None:
            raise ValueError('Verzi NewsRS Desktop určuje src-tauri/Cargo.toml.')
        with (TAURI / 'Cargo.toml').open('rb') as manifest:
            version = tomllib.load(manifest)['package']['version']
        metainfo = ElementTree.parse(TAURI_METAINFO)
        latest_release = metainfo.find('./releases/release')
        if latest_release is None or latest_release.get('version') != version:
            raise ValueError('Poslední verze v AppStream musí odpovídat src-tauri/Cargo.toml.')
        homepage = metainfo.findtext('./url[@type="homepage"]')
    else:
        version = prototype_version(version)
    if sys.version_info[:2] != (3, 14) or sys.platform != 'linux' or os.uname().machine != 'x86_64':
        raise ValueError('Tento prototyp se sestavuje pouze na Linuxu x86_64 s Pythonem 3.14.')
    os_release = platform.freedesktop_os_release()
    if os_release.get('ID') != 'ubuntu' or os_release.get('VERSION_ID') != '26.04':
        raise ValueError('Tento prototyp je omezený na Ubuntu 26.04.')
    wheels = wheelhouse.expanduser().resolve(strict=True)
    if not wheels.is_dir():
        raise ValueError('Adresář s wheel balíčky neexistuje.')
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise ValueError('Výstup už existuje nebo jeho složka není dostupná.')
    source = PROJECT / 'backend/newsrs'
    web = PROJECT / 'frontend/dist'
    visual = PROJECT / 'frontend/visual-dist'
    if not (web / 'index.html').is_file():
        raise ValueError('Chybí sestavený frontend/dist.')
    if not all((visual / name).is_file() for name in ('visual-output.html', 'visual.js', 'visual.css')):
        raise ValueError('Chybí sestavený frontend/visual-dist.')
    safe_tree(source)
    safe_tree(web)
    safe_tree(visual)
    lock_path = PROJECT / 'frontend/package-lock.json'
    frontend_licenses = []
    try:
        lock = json.loads(lock_path.read_text(encoding='utf-8'))['packages']
        for name in FRONTEND_LIBRARIES:
            library = PROJECT / 'frontend/node_modules' / name
            metadata = library / 'package.json'
            license_path = library / 'LICENSE'
            if library.is_symlink() or metadata.is_symlink() or license_path.is_symlink():
                raise ValueError(f'Symbolický odkaz ve frontendové závislosti: {name}')
            installed = json.loads(metadata.read_text(encoding='utf-8'))['version']
            if installed != lock['node_modules/' + name]['version'] or not license_path.is_file():
                raise ValueError(f'Frontendová závislost nesouhlasí s lock souborem: {name}')
            frontend_licenses.append((name, installed, license_path))
    except (KeyError, TypeError) as error:
        raise ValueError('Frontendový lock soubor nebo metadata nejsou úplná.') from error
    package_name = 'newsrs-desktop' if tauri else 'newsrs-prototype'
    if tauri:
        target = Path(os.environ.get('CARGO_TARGET_DIR', TAURI / 'target')).resolve()
        subprocess.run(['cargo', 'build', '--locked', '--release', '--manifest-path',
                        str(TAURI / 'Cargo.toml'), '--target-dir', str(target)], check=True)
        native_window = target / 'release/newsrs-window'
    with tempfile.TemporaryDirectory(prefix='newsrs-deb-build-') as directory:
        stage = Path(directory) / 'stage'
        metadata = stage / 'DEBIAN'
        python_dir = stage / 'usr/lib' / package_name / 'python'
        web_dir = stage / 'usr/share' / package_name / 'web'
        bin_dir = stage / 'usr/bin'
        doc_dir = stage / 'usr/share/doc' / package_name
        applications_dir = stage / 'usr/share/applications'
        for path in (metadata, python_dir, bin_dir, doc_dir, applications_dir):
            path.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, '-m', 'pip', '--isolated', 'install', '--disable-pip-version-check',
                        '--no-input', '--no-index', '--find-links', str(wheels), '--only-binary=:all:',
                        '--require-hashes', '--ignore-installed', '--no-deps', '--no-compile', '--target', str(python_dir),
                        '-r', str(PROJECT / 'backend/requirements.txt')], check=True)
        # Entry-point scripts emitted by pip contain build-machine paths; the
        # package invokes its own launcher and does not ship those scripts.
        pip_bin = python_dir / 'bin'
        if pip_bin.is_symlink():
            raise ValueError('Nepovolený symbolický odkaz v závislostech.')
        if pip_bin.exists():
            shutil.rmtree(pip_bin)
        safe_tree(python_dir)
        shutil.copytree(source, python_dir / 'newsrs', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(web, web_dir)
        shutil.copytree(visual, web_dir.with_name('visual'))
        control = CONTROL.format(version=version)
        launcher_script = LAUNCHER
        if tauri:
            control = (control.replace('newsrs-prototype', package_name)
                       .replace('openssh-client\n', 'openssh-client, libwebkit2gtk-4.1-0, gstreamer1.0-plugins-good\n')
                       .replace('Local NewsRS prototype', 'NewsRS Desktop')
                       .replace('Browser interface and backend', 'Desktop window and local backend'))
            launcher_script = launcher_script.replace('newsrs-prototype', package_name).replace(
                'newsrs.desktop_launcher --web-dir', f'newsrs.desktop_launcher --native-window "$prefix/lib/{package_name}/newsrs-window" --web-dir')
            shutil.copyfile(native_window, python_dir.parent / 'newsrs-window')
            (python_dir.parent / 'newsrs-window').chmod(0o755)
            icon = stage / 'usr/share/icons/hicolor/256x256/apps/cz.newsrs.desktop.png'
            icon.parent.mkdir(parents=True)
            shutil.copyfile(TAURI / 'icons/icon.png', icon)
            (applications_dir / 'cz.newsrs.desktop.desktop').write_text(TAURI_DESKTOP_ENTRY, encoding='utf-8')
            metainfo_dir = stage / 'usr/share/metainfo'
            metainfo_dir.mkdir()
            shutil.copyfile(TAURI_METAINFO, metainfo_dir / TAURI_METAINFO.name)
            if homepage:
                control += f'Homepage: {homepage}\n'
        else:
            (applications_dir / 'newsrs-prototype.desktop').write_text(DESKTOP_ENTRY, encoding='utf-8')
            (applications_dir / 'newsrs-flatpak-worker.desktop').write_text(WORKER_DESKTOP_ENTRY, encoding='utf-8')
        launcher = bin_dir / package_name
        launcher.write_text(launcher_script, encoding='utf-8')
        launcher.chmod(0o755)
        (doc_dir / 'PROTOTYPE.txt').write_text(NOTICE.replace('newsrs-prototype', package_name), encoding='utf-8')
        for name in ('LICENSE', 'NOTICE'):
            shutil.copyfile(PROJECT / name, doc_dir / name)
        shutil.copyfile(PROJECT / 'backend/requirements.txt', doc_dir / 'python-requirements.lock.txt')
        shutil.copyfile(lock_path, doc_dir / 'frontend-package-lock.json')
        licenses_dir = doc_dir / 'frontend-licenses'
        licenses_dir.mkdir()
        for name, version, license_path in frontend_licenses:
            shutil.copyfile(license_path, licenses_dir / f'{name}-{version}.txt')
        if tauri:
            size = subprocess.check_output(['du', '-sk', str(stage / 'usr')], text=True).split()[0]
            control += f'Installed-Size: {int(size)}\n'
        (metadata / 'control').write_text(control, encoding='utf-8')
        staged_package = Path(directory) / 'package.deb'
        subprocess.run(['dpkg-deb', '--root-owner-group', '--build', str(stage), str(staged_package)], check=True)
        # Exclusive creation prevents accidental replacement of any existing file.
        with output.open('xb') as target, staged_package.open('rb') as source_file:
            shutil.copyfileobj(source_file, target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheelhouse', type=Path, required=True, help='Předem připravené ověřené wheel soubory.')
    parser.add_argument('--output', type=Path, required=True, help='Nový soubor .deb, který ještě neexistuje.')
    version = parser.add_mutually_exclusive_group(required=True)
    version.add_argument('--version', help='Verze webového prototypu, např. 0.0.0~prototype20261104.6.')
    version.add_argument('--tauri', action='store_true', help='Sestavit NewsRS Desktop s verzí z Cargo.toml.')
    args = parser.parse_args()
    try:
        build(args.wheelhouse, args.output, args.version, tauri=args.tauri)
    except (OSError, ValueError, ElementTree.ParseError, subprocess.CalledProcessError) as error:
        print(f'Sestavení se nezdařilo: {error}', file=sys.stderr)
        return 1
    print(f'Místní prototyp vytvořen: {args.output}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
