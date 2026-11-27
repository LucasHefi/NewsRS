import json
import os
from pathlib import Path
import signal
import socket
from threading import Event, Thread
import time
from datetime import datetime, timezone
from urllib.request import ProxyHandler, build_opener

work = Path(__file__).resolve().parent
os.environ.update(NEWSRS_DATA_DIR=str(work/'data'), XDG_CONFIG_HOME=str(work/'config'),
                  XDG_DATA_HOME=str(work/'xdg-data'), XDG_CACHE_HOME=str(work/'cache'),
                  XDG_STATE_HOME=str(work/'state'), NEWSRS_MUSIC_WORKER_MODE='external')
from newsrs.db import default_database_path
from newsrs.migrate import upgrade_database
from newsrs.local_ui import mount_web
from newsrs.main import app
import uvicorn

upgrade_database(default_database_path())
listener = socket.socket()
listener.bind(('127.0.0.1', 0))
listener.listen(32)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, work/'web')
server = uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False))
thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
thread.start()
stopping = Event()
signal.signal(signal.SIGTERM, lambda *_: stopping.set())
signal.signal(signal.SIGINT, lambda *_: stopping.set())
for _ in range(300):
    if server.started:
        break
    if not thread.is_alive():
        raise SystemExit('Uvicorn stopped during startup')
    time.sleep(.1)
else:
    raise SystemExit('Startup timed out')
(work/'origin').write_text(origin)
opener = build_opener(ProxyHandler({}))
started = time.monotonic()
checkpoint = 0
try:
    with (work/'measurements.jsonl').open('x', buffering=1) as log:
        while thread.is_alive() and not stopping.is_set():
            elapsed = time.monotonic() - started
            row = {'observed_at': datetime.now(timezone.utc).isoformat(), 'elapsed_seconds': round(elapsed, 3)}
            try:
                with opener.open(origin+'/api/v1/system/history', timeout=10) as response:
                    samples = json.load(response)['samples']
                row.update(samples=len(samples), first=samples[0] if samples else None,
                           last=samples[-1] if samples else None,
                           max_gap_seconds=max((abs((datetime.fromisoformat(b['observed_at']) -
                               datetime.fromisoformat(a['observed_at'])).total_seconds())
                               for a,b in zip(samples, samples[1:])), default=None))
            except (OSError, ValueError, KeyError) as error:
                row['error'] = str(error)
            log.write(json.dumps(row)+'\n')
            if elapsed >= 86400:
                (work/'completed.json').write_text(json.dumps(row)+'\n')
                break
            checkpoint += 1
            next_check = min(86400, checkpoint*300)
            stopping.wait(max(0, next_check - (time.monotonic() - started)))
finally:
    server.should_exit = True
    thread.join(30)
