#!/usr/bin/env python3
"""Unpack, replace and remove two pinned DEBs in a disposable namespace.

No package is configured or installed on the host. The tested data is a
synthetic marker inside the temporary root. Requires Linux bubblewrap and dpkg.
"""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

RUNNER = r'''
import json, subprocess
from pathlib import Path
root=Path('/work/root'); marker=root/'var/lib/newsrs-fixture/user-data';marker.parent.mkdir(parents=True);marker.write_text('synthetic-preserve')
def dpkg(*args):
 p=subprocess.run(['/usr/bin/dpkg','--root='+str(root),'--log=/work/dpkg.log',*args],capture_output=True,text=True,timeout=45)
 if p.returncode: raise RuntimeError(p.stderr[-1000:])
def version():
 return subprocess.run(['/usr/bin/dpkg-query','--admindir='+str(root/'var/lib/dpkg'),'-W','-f=${Version}','newsrs-prototype'],capture_output=True,text=True,check=True).stdout
dpkg('--unpack','/work/old.deb'); a=version()
if not (root/'usr/bin/newsrs-prototype').is_file() or marker.read_text()!='synthetic-preserve': raise RuntimeError('initial unpack failed')
dpkg('--unpack','/work/new.deb'); b=version()
if not (root/'usr/bin/newsrs-prototype').is_file() or marker.read_text()!='synthetic-preserve': raise RuntimeError('replacement unpack failed')
dpkg('--remove','newsrs-prototype')
if (root/'usr/bin/newsrs-prototype').exists() or marker.read_text()!='synthetic-preserve': raise RuntimeError('remove failed')
print(json.dumps({'old_unpacked_version':a,'new_unpacked_version':b,'synthetic_data_survives':True,'package_removed':True,'configured':False}))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-dpkg', action='store_true')
    parser.add_argument('--old', type=Path, required=True); parser.add_argument('--old-sha256', required=True)
    parser.add_argument('--new', type=Path, required=True); parser.add_argument('--new-sha256', required=True)
    args=parser.parse_args()
    if not args.run_synthetic_dpkg:
        parser.error('Pass --run-synthetic-dpkg for the disposable dpkg test.')
    packages=[]
    for path,digest in ((args.old,args.old_sha256),(args.new,args.new_sha256)):
        path=path.resolve(strict=True)
        if not re.fullmatch('[0-9a-f]{64}',digest) or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            parser.error('Package hash does not match the expected value.')
        packages.append(path)
    with tempfile.TemporaryDirectory(prefix='newsrs-dpkg-upgrade-') as directory:
        command=['bwrap','--die-with-parent','--unshare-all','--uid','0','--gid','0','--ro-bind','/usr','/usr',
            '--symlink','usr/bin','/bin','--ro-bind','/lib','/lib','--ro-bind','/lib64','/lib64',
            '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/var','--tmpfs','/run',
            '--bind',directory,'/work','--ro-bind',str(packages[0]),'/work/old.deb','--ro-bind',str(packages[1]),'/work/new.deb',
            '--clearenv','--setenv','PATH','/usr/sbin:/usr/bin:/bin','--setenv','HOME','/tmp',
            '/usr/bin/python3','-c',RUNNER]
        subprocess.run(command,check=True,stdin=subprocess.DEVNULL,timeout=150)
    return 0


if __name__=='__main__':
    sys.exit(main())
