"""Run the normal local UI with a short session timeout, only for a disposable test."""
import os
from pathlib import Path
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
data = Path(os.environ.get('NEWSRS_DATA_DIR', '')).resolve(strict=True)
if (not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or data.name != 'data'
        or not data.parent.name.startswith('newsrs-login-probe-')):
    raise SystemExit('Requires the disposable access-test directory.')
sys.path.insert(0, str(root/'backend'))
import newsrs.local_access as access
from newsrs.local_ui import main

access._IDLE = 4
raise SystemExit(main())
