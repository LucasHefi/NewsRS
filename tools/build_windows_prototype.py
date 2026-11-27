#!/usr/bin/env python3
"""Assemble a disposable Windows-only installer staging tree, never publish it."""
import argparse
import os
from pathlib import Path
import platform
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def ignored(_directory, names):
    return {name for name in names if name in {'__pycache__', 'site-packages', 'test', 'tests'} or name.endswith(('.pyc', '.pyo'))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or platform.machine().lower() not in ('amd64', 'x86_64'):
        parser.error('Windows x64 is required.')
    if sys.version_info[:2] != (3, 14) or sys.prefix == sys.base_prefix:
        parser.error('Use a dedicated CPython 3.14 virtual environment with locked dependencies.')
    stage = args.stage.absolute()
    if os.path.lexists(stage):
        parser.error('Stage must not already exist.')
    web = ROOT / 'frontend' / 'dist'
    packages = Path(sys.prefix) / 'Lib' / 'site-packages'
    base = Path(sys.base_prefix)
    if not (web / 'index.html').is_file() or not (packages / 'fastapi').is_dir() or not (base / 'python.exe').is_file():
        parser.error('Built frontend, backend dependencies or Python runtime missing.')
    stage.mkdir(parents=True)
    for name in ('LICENSE', 'NOTICE'):
        shutil.copy2(ROOT / name, stage / name)
    runtime = stage / 'runtime'; runtime.mkdir()
    for name in ('python.exe', 'pythonw.exe', 'python3.dll', 'python314.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        source = base / name
        if source.is_file(): shutil.copy2(source, runtime / name)
    if not (runtime / 'python314.dll').is_file(): raise RuntimeError('Python DLL missing.')
    shutil.copytree(base / 'DLLs', runtime / 'DLLs', ignore=ignored)
    shutil.copytree(base / 'Lib', runtime / 'Lib', ignore=ignored)
    shutil.copytree(packages, runtime / 'Lib' / 'site-packages', ignore=lambda _d, names: {n for n in names if n == '__pycache__' or n.endswith(('.pyc','.pyo'))})
    app = stage / 'app'; app.mkdir()
    backend = app / 'backend'; backend.mkdir()
    shutil.copytree(ROOT / 'backend' / 'newsrs', backend / 'newsrs', ignore=ignored)
    shutil.copytree(web, app / 'web', ignore=ignored)
    for name in ('launch.py', 'NewsRS.cmd'): shutil.copy2(ROOT / 'packaging' / 'windows' / name, stage / name)
    print(f'Prepared internal Windows stage: {stage}')


if __name__ == '__main__': main()
