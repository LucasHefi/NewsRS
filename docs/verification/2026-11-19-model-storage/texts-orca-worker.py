"""Read Orca output from a disposable Xvfb, AT-SPI and Chromium session."""
import json
import os
from pathlib import Path
import subprocess
import time

home = Path('/probe/home')
assert Path.home() == home and not Path('/dev/snd').exists() and not Path('/home/jolanda').exists()
Path('/tmp/.X11-unix').mkdir(mode=0o1777)
runtime = Path('/run/user/0')
runtime.mkdir(mode=0o700, parents=True)
env = {**os.environ, 'DISPLAY': ':97', 'XDG_RUNTIME_DIR': str(runtime),
       'XDG_CONFIG_HOME': str(home/'config'), 'XDG_CACHE_HOME': str(home/'cache'),
       'XDG_DATA_HOME': str(home/'share'), 'NO_AT_BRIDGE': '0', 'GTK_MODULES': 'gail:atk-bridge',
       'PULSE_SERVER': 'unix:/probe/no-pulse', 'SPEECHD_CMD': '/probe/no-speech',
       'NEWSRS_TEXTS_ORCA': '1', 'NODE_PATH': '/probe/node_modules'}
xvfb = orca = None
try:
    xvfb = subprocess.Popen(['/usr/bin/Xvfb', ':97', '-screen', '0', '1024x768x24', '-nolisten', 'tcp', '-noreset'], env=env)
    for _ in range(80):
        if Path('/tmp/.X11-unix/X97').exists():
            break
        assert xvfb.poll() is None
        time.sleep(.05)
    else:
        raise RuntimeError('Isolated X server unavailable')
    log = home/'orca.log'
    orca = subprocess.Popen(['/usr/bin/orca', '--debug-file', str(log)], env=env, stdout=subprocess.DEVNULL)
    time.sleep(3)
    assert orca.poll() is None
    browser = subprocess.run(['/usr/bin/node', '/probe/texts.cjs'], cwd='/project', env=env,
                             capture_output=True, text=True, timeout=100)
    assert browser.returncode == 0, browser.stderr[-3000:]
    orca.terminate()
    orca.wait(timeout=10)
    lines = [line for line in log.read_text(errors='replace').splitlines() if 'SPEECH OUTPUT:' in line]
    checks = {name: any(phrase in line for line in lines) for name, phrase in [
        ('history', 'Historie textu'), ('conflict', 'Text mezitím někdo změnil'),
        ('rebase', 'Použít uloženou verzi jako základ dalšího uložení'), ('title_focus', 'Název textu')]}
    print(json.dumps({'ok': all(checks.values()), 'speech': checks, 'speech_lines': len(lines),
                      'browser': json.loads(browser.stdout.splitlines()[-1]), 'private_profile': True,
                      'matched_lines': [line for line in lines if any(phrase in line for phrase in (
                          'Historie textu', 'Text mezitím', 'Použít uloženou', 'Název textu'))]}, ensure_ascii=False))
    assert all(checks.values()), checks
finally:
    for process in (orca, xvfb):
        if process is None or process.poll() is not None:
            continue
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
