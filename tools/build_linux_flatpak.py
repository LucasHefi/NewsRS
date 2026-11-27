#!/usr/bin/env python3
"""Build an uninstalled, local-only Flatpak prototype using an offline wheelhouse.

The installed Platform is used as the SDK because this prototype compiles no
native code. No system installation, model download, or release is performed.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from build_linux_deb import FRONTEND_LIBRARIES, NOTICE, PROJECT, safe_tree


APP_ID = 'io.github.LucasHefi.NewsRS'
BRANCH = 'prototype'
RUNTIME = 'org.freedesktop.Platform'
RUNTIME_VERSION = '26.08'
STUDIO_ENGINE = '~/.local/share/localhost-recording-studio/engines/yue2.cpp/build'
STUDIO_MODELS = '~/.local/share/localhost-recording-studio/models/yue2-3b/gguf'
LAUNCHER = '''#!/bin/sh
set -eu
export PYTHONPATH=/app/lib/newsrs/python
export PYTHONNOUSERSITE=1
export PYTHONUTF8=1
# The current worker uses another sandbox, which is not available here.
export NEWSRS_MUSIC_WORKER_MODE=external
exec /usr/bin/python3 -s -m newsrs.desktop_launcher --web-dir /app/share/newsrs/web
'''
DESKTOP = f'''[Desktop Entry]
Type=Application
Name=NewsRS (prototyp)
Comment=Místní aplikace pro zprávy, hudbu a vysílání
Exec=newsrs-prototype
Icon={APP_ID}
Terminal=false
Categories=AudioVideo;Audio;
'''
ICON = '''<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
<rect x="4" y="4" width="120" height="120" rx="24" fill="#20252b"/>
<path d="M27 94V34h13l34 39V34h15v60H76L42 55v39z" fill="#e9f5f4"/>
<path d="M96 43v42" stroke="#39cfbb" stroke-width="8" stroke-linecap="round"/>
</svg>
'''


def build(wheelhouse: Path, output: Path) -> None:
    if sys.platform != 'linux' or sys.version_info[:2] != (3, 14) or os.uname().machine != 'x86_64':
        raise ValueError('Tento prototyp se sestavuje na Linuxu x86_64 s Pythonem 3.14.')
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
    lock = json.loads(lock_path.read_text(encoding='utf-8'))['packages']
    licenses = []
    for name in FRONTEND_LIBRARIES:
        library = PROJECT / 'frontend/node_modules' / name
        metadata, license_path = library / 'package.json', library / 'LICENSE'
        if library.is_symlink() or metadata.is_symlink() or license_path.is_symlink():
            raise ValueError(f'Symbolický odkaz ve frontendové závislosti: {name}')
        installed = json.loads(metadata.read_text(encoding='utf-8'))['version']
        if installed != lock['node_modules/' + name]['version'] or not license_path.is_file():
            raise ValueError(f'Frontendová závislost nesouhlasí s lock souborem: {name}')
        licenses.append((name, installed, license_path))

    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-build-') as temporary:
        root = Path(temporary)
        stage, repo = root / 'stage', root / 'repo'
        # This works offline with the installed runtime and copies only app files.
        subprocess.run(['flatpak', 'build-init', '--arch=x86_64', str(stage), APP_ID,
                        RUNTIME, RUNTIME, RUNTIME_VERSION], check=True)
        app = stage / 'files'
        python_dir = app / 'lib/newsrs/python'
        python_dir.mkdir(parents=True)
        subprocess.run([sys.executable, '-m', 'pip', '--isolated', 'install', '--disable-pip-version-check',
                        '--no-input', '--no-index', '--find-links', str(wheels), '--only-binary=:all:',
                        '--require-hashes', '--ignore-installed', '--no-deps', '--no-compile',
                        '--target', str(python_dir), '-r', str(PROJECT / 'backend/requirements.txt')], check=True)
        pip_bin = python_dir / 'bin'
        if pip_bin.is_symlink():
            raise ValueError('Nepovolený symbolický odkaz v závislostech.')
        if pip_bin.exists():
            shutil.rmtree(pip_bin)
        safe_tree(python_dir)
        shutil.copytree(source, python_dir / 'newsrs', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(web, app / 'share/newsrs/web')
        shutil.copytree(visual, app / 'share/newsrs/visual')
        launcher = app / 'bin/newsrs-prototype'
        launcher.parent.mkdir(parents=True)
        launcher.write_text(LAUNCHER, encoding='utf-8')
        launcher.chmod(0o755)
        desktop = app / f'share/applications/{APP_ID}.desktop'
        desktop.parent.mkdir(parents=True)
        desktop.write_text(DESKTOP, encoding='utf-8')
        icon = app / f'share/icons/hicolor/scalable/apps/{APP_ID}.svg'
        icon.parent.mkdir(parents=True)
        icon.write_text(ICON, encoding='utf-8')
        doc_dir = app / 'share/doc/newsrs-prototype'
        doc_dir.mkdir(parents=True)
        notice = NOTICE.replace('/usr/lib/newsrs-prototype/python', '/app/lib/newsrs/python')
        (doc_dir / 'PROTOTYPE.txt').write_text(notice, encoding='utf-8')
        for name in ('LICENSE', 'NOTICE'):
            shutil.copyfile(PROJECT / name, doc_dir / name)
        shutil.copyfile(PROJECT / 'backend/requirements.txt', doc_dir / 'python-requirements.lock.txt')
        shutil.copyfile(lock_path, doc_dir / 'frontend-package-lock.json')
        license_dir = doc_dir / 'frontend-licenses'
        license_dir.mkdir()
        for name, version, license_path in licenses:
            shutil.copyfile(license_path, license_dir / f'{name}-{version}.txt')
        subprocess.run(['flatpak', 'build-finish', '--no-inherit-permissions',
                        '--command=newsrs-prototype', '--share=network', '--share=ipc',
                        '--socket=wayland', '--socket=fallback-x11',
                        '--talk-name=org.freedesktop.secrets',
                        '--filesystem=xdg-run/newsrs-audio:ro',
                        f'--filesystem={STUDIO_ENGINE}:ro', f'--filesystem={STUDIO_MODELS}:ro',
                        str(stage)], check=True)
        subprocess.run(['flatpak', 'build-export', str(repo), str(stage), BRANCH], check=True)
        staged = root / 'prototype.flatpak'
        subprocess.run(['flatpak', 'build-bundle', '--arch=x86_64', str(repo), str(staged), APP_ID, BRANCH], check=True)
        with output.open('xb') as destination, staged.open('rb') as bundle:
            shutil.copyfileobj(bundle, destination)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheelhouse', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args.wheelhouse, args.output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f'Sestavení se nezdařilo: {error}', file=sys.stderr)
        return 1
    print(f'Místní prototyp vytvořen: {args.output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
