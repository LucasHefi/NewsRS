#!/usr/bin/env python3
"""Check a read-only grant and a separate ungranted test file in Flatpak."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    workspace = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix="newsrs-flatpak-probe-", dir=workspace) as temporary:
        root = Path(temporary)
        allowed = root / "allowed"
        allowed.mkdir()
        (allowed / "model-marker").write_text("newsrs-test-marker", encoding="utf-8")
        (root / "private-marker").write_text("not-granted", encoding="utf-8")
        probe = '''import json, pathlib, sys
allowed, private = map(pathlib.Path, sys.argv[1:])
read_ok = (allowed / "model-marker").read_text() == "newsrs-test-marker"
try:
    (allowed / "write-marker").write_text("unexpected")
    write_blocked = False
except OSError:
    write_blocked = True
try:
    private.read_text()
    private_blocked = False
except OSError:
    private_blocked = True
print(json.dumps(dict(read_ok=read_ok, write_blocked=write_blocked, private_blocked=private_blocked)))
sys.exit(0 if read_ok and write_blocked and private_blocked else 1)
'''
        command = ["flatpak", "run", "--nofilesystem=host", f"--filesystem={allowed}:ro",
                   "--command=python3", "com.obsproject.Studio", "-c", probe,
                   str(allowed), str(root / "private-marker")]
        return subprocess.run(command, timeout=20).returncode


if __name__ == "__main__":
    sys.exit(main())
