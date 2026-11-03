#!/usr/bin/env python3
"""Build the experimental Linux VST3 host against an explicitly supplied SDK."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('public.sdk/source/vst/hosting/module.cpp', 'public.sdk/source/vst/hosting/module_linux.cpp',
           'public.sdk/source/vst/hosting/hostclasses.cpp', 'public.sdk/source/vst/hosting/pluginterfacesupport.cpp',
           'public.sdk/source/vst/utility/stringconvert.cpp', 'public.sdk/source/common/commonstringconvert.cpp',
           'pluginterfaces/base/funknown.cpp', 'pluginterfaces/base/coreiids.cpp', 'public.sdk/source/vst/vstinitiids.cpp')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'linux' or not Path('/usr/bin/g++').is_file():
        parser.error('This prototype needs Linux and /usr/bin/g++.')
    sdk = args.sdk_dir.resolve(strict=True)
    if not sdk.is_dir() or not all((sdk / name).is_file() for name in SOURCES):
        parser.error('The VST3 SDK sources are incomplete.')
    output = args.output.absolute()
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        parser.error('Output must be a new file in an existing directory.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-build-') as directory:
        binary = Path(directory) / 'vst3-host'
        command = ['/usr/bin/g++','-std=c++17','-O2','-g0','-I',str(sdk),str(ROOT/'native/vst3_host/main.cpp')]
        command.extend(str(sdk / name) for name in SOURCES)
        command.extend(['-ldl','-pthread','-o',str(binary)])
        subprocess.run(command, check=True, timeout=120)
        fd, temporary = tempfile.mkstemp(prefix='.newsrs-vst3-build-', dir=output.parent)
        try:
            with os.fdopen(fd, 'wb') as target, binary.open('rb') as source:
                shutil.copyfileobj(source, target)
                os.fchmod(target.fileno(), 0o755)
                target.flush(); os.fsync(target.fileno())
            os.link(temporary, output, follow_symlinks=False)
        finally:
            os.unlink(temporary)
    print(str(output))
    return 0


if __name__ == '__main__':
    sys.exit(main())
