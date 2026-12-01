#!/usr/bin/env python3
"""Exercise NewsRS with a real browser on a disposable hosted Windows runner.

All data and the browser profile are newly created below RUNNER_TEMP. The
single public RSS read uses no account, credentials, or user content.
"""
from contextlib import closing
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from windows_obs_vst2 import listener_owned_by

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = 'http://127.0.0.1:18765'
RSS = 'https://www.irozhlas.cz/rss/irozhlas/sportovni-zpravy'


def request(url, method='GET', payload=None, timeout=10, limit=2 * 1024 * 1024):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'Content-Type': 'application/json'} if data is not None else {})
    with OPENER.open(req, timeout=timeout) as response:
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise RuntimeError(f'Response exceeded the {limit}-byte probe limit')
        return response.status, raw


def wait_for(test, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = test()
            if value:
                return value
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(.25)
    raise RuntimeError('Timed out waiting for test state')


def verify_windows_metrics():
    from newsrs.windows_metrics import program_files, system_directory
    status, raw = request(BASE + '/api/v1/system/metrics')
    if status != 200: raise RuntimeError('Windows metrics endpoint failed')
    metrics = json.loads(raw)
    cpu = metrics['cpu']; memory = metrics['memory']['values']; network = metrics['network']
    if cpu['source'] != 'Windows GetSystemTimes (nad 64 procesorů jen skupina vlákna)' or not isinstance(cpu['utilization_percent'], (float, int)) or not 0 <= cpu['utilization_percent'] <= 100:
        raise RuntimeError('Windows CPU measurement was unavailable or invalid')
    if metrics['memory']['source'] != 'Windows GlobalMemoryStatusEx' or not memory or not 0 <= memory['available_bytes'] <= memory['total_bytes']:
        raise RuntimeError('Windows memory measurement was unavailable or invalid')
    if network['source'] != 'Windows GetIfTable2' or not isinstance(network['interfaces'], list) or not network['interfaces']:
        raise RuntimeError('Windows network measurement was unavailable or empty')
    if any(not isinstance(item['interface'], str) or not item['interface'] or
           any(value is not None and (type(value) is not int or value < 0) for value in
               (item['receive_bytes_per_second'], item['send_bytes_per_second'])) for item in network['interfaces']):
        raise RuntimeError('Windows network counters were invalid')
    if metrics['thermal']['sensors'] is not None:
        raise RuntimeError('Unsupported temperature sensors must remain unknown')
    if system_directory() is None or program_files() is None:
        raise RuntimeError('Windows system folders were not detected')
    # Independently cross-check physical RAM against GetPerformanceInfo.
    class Performance(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_uint32)] + [(name, ctypes.c_size_t) for name in
            ('commit_total', 'commit_limit', 'commit_peak', 'physical_total', 'physical_available', 'system_cache',
             'kernel_total', 'kernel_paged', 'kernel_nonpaged', 'page_size')] + [(name, ctypes.c_uint32) for name in
            ('handle_count', 'process_count', 'thread_count')]
    performance = Performance(); performance.cb = ctypes.sizeof(performance)
    psapi = ctypes.WinDLL('psapi.dll', winmode=0x00000800)
    get = psapi.GetPerformanceInfo; get.argtypes = [ctypes.POINTER(Performance), ctypes.c_uint32]; get.restype = ctypes.c_int32
    if not get(ctypes.byref(performance), performance.cb): raise RuntimeError('Independent memory query failed')
    independent_total = performance.physical_total * performance.page_size
    if abs(independent_total - memory['total_bytes']) > 16 * 1024 * 1024:
        raise RuntimeError('Physical memory differs from independent Windows API')
    alerts = json.loads(request(BASE + '/api/v1/alerts')[1])
    if alerts['checks']['disk'] != 'available': raise RuntimeError('Windows disk availability was not measured')
    if metrics['gpu']['devices'] is None and alerts['checks']['gpu'] != 'unknown':
        raise RuntimeError('Missing GPU readings were reported as known')
    print(json.dumps({'windows_cpu_measured': True, 'windows_memory_matches_independent_api': True,
                      'windows_network_interfaces': len(network['interfaces']), 'windows_disk_available': True,
                      'gpu_detected': metrics['gpu']['devices'] is not None}), flush=True)


def verify_windows_alerts(browser, data_dir):
    """Exercise real disk measurement and alert history on disposable data."""
    free = ctypes.c_uint64()
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
    query = kernel.GetDiskFreeSpaceExW
    query.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint64),
                      ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64)]
    query.restype = ctypes.c_int32
    if not query(str(data_dir), ctypes.byref(free), None, None):
        raise RuntimeError('Independent disk measurement failed')
    # High thresholds are confined to the disposable database. Do not fill a disk.
    if free.value >= 1048575 * 1024 ** 2:
        raise RuntimeError('Runner disk exceeds the test threshold')
    thresholds = json.loads(request(BASE + '/api/v1/alert-thresholds')[1])
    configured = {**thresholds, 'disk_warning_mib':1048576, 'disk_critical_mib':1048575}
    status, _ = request(BASE + '/api/v1/alert-thresholds', 'PUT', configured)
    if status != 200: raise RuntimeError('Could not configure disposable alert thresholds')
    snapshot = json.loads(request(BASE + '/api/v1/alerts')[1])
    issue = next((item for item in snapshot['issues'] if item['key'] == 'disk'), None)
    if (snapshot['checks']['disk'] != 'available' or not issue or issue['severity'] != 'critical'
            or abs(issue['available_bytes'] - free.value) > 128 * 1024 ** 2):
        raise RuntimeError('Disk alert did not match the independent Windows measurement')
    def recorded():
        events = json.loads(request(BASE + '/api/v1/alert-history')[1])['events']
        return any(item['key'] == 'disk' and item['state'] == 'critical' and item['coverage'] == 'available'
                   for item in events)
    wait_for(recorded, timeout=45)
    browser.run('POST', '/url', {'url': BASE + '/'})
    browser.click('button[aria-label^="Upozornění:"]')
    wait_for(lambda: browser.run('POST', '/execute/sync', {'script':
        "return !!document.querySelector('#alert-center') && document.querySelector('#alert-center').innerText.includes('Na úložišti dat aplikace zbývá')",
        'args': []}), timeout=40)
    print(json.dumps({'windows_disk_matches_independent_api': True, 'critical_disk_alert_in_ui': True,
                      'critical_disk_alert_recorded': True}), flush=True)


def verify_prompt_search(browser):
    """Find and select a synthetic prompt beyond the former 200-item limit."""
    for i in range(205):
        status, _ = request(BASE + '/api/v1/prompts', 'POST', {'name': f'A {i:03}', 'instruction': 'Fiktivní pokyny'})
        if status != 201: raise RuntimeError('Could not seed synthetic prompts')
    status, raw = request(BASE + '/api/v1/prompts', 'POST', {'name': 'Žlutý %_', 'instruction': 'Cílové fiktivní pokyny'})
    if status != 201: raise RuntimeError('Could not seed target prompt')
    target = json.loads(raw)
    if len(json.loads(request(BASE + '/api/v1/prompts')[1])) != 200:
        raise RuntimeError('Unexpected default prompt limit')
    query = urllib.parse.urlencode({'q': 'žLUTÝ %_', 'limit': 51})
    matches = json.loads(request(BASE + '/api/v1/prompts?' + query)[1])
    if len(matches) != 1 or matches[0]['id'] != target['id']:
        raise RuntimeError('Filtered prompt was not found beyond the old limit')
    browser.click('aside nav li:nth-child(3) button')
    browser.fill('#prompt-search', 'žLUTÝ %_')
    browser.click('section[aria-labelledby="prompt-search-title"] form button')
    script = "return [...document.querySelectorAll('#local-gen-prompt option')].some(o => o.value === arguments[0])"
    wait_for(lambda: browser.run('POST', '/execute/sync', {'script': script, 'args': [target['id']]}))

    script = "const e=document.querySelector('#local-gen-prompt'); e.value=arguments[0]; e.dispatchEvent(new Event('change',{bubbles:true})); return e.value"
    if browser.run('POST', '/execute/sync', {'script': script, 'args': [target['id']]}) != target['id']:
        raise RuntimeError('Target prompt could not be selected in the browser')
    browser.run('POST', '/element/' + browser.element('#prompt-search') + '/clear', {})
    browser.fill('#prompt-search', 'A 0')
    browser.click('section[aria-labelledby="prompt-search-title"] form button')
    script = "const e=document.querySelector('#local-gen-prompt'); return e && ![...e.options].some(o=>o.value===arguments[0]) && e.value===''"
    wait_for(lambda: browser.run('POST', '/execute/sync', {'script': script, 'args': [target['id']]}))
    print(json.dumps({'windows_prompt_beyond_200_found': True, 'unicode_and_literal_search': True,
                      'browser_prompt_selection_cleared_on_search': True}), flush=True)

def verify_scene_revision_restore(browser):
    """Restore a prior text-only scene as a new revision in the real Windows UI."""
    status, raw = request(BASE + '/api/v1/visual/scenes', 'POST',
                          {'name': 'Windows test scény', 'text_layers': [{'content': 'Původní text'}]})
    if status != 201: raise RuntimeError('Scene setup failed')
    scene = json.loads(raw); url = BASE + '/api/v1/visual/scenes/' + scene['id']
    status, raw = request(url, 'PUT', {'name': 'Windows test scény', 'items': [], 'overlays': [],
                                       'text_layers': [{'content': 'Novější text'}], 'transition': 'cut', 'expected_revision': 1})
    if status != 200 or json.loads(raw)['revision'] != 2: raise RuntimeError('Scene version setup failed')
    def run(script): return browser.run('POST', '/execute/sync', {'script': script, 'args': []})
    browser.run('POST', '/url', {'url': BASE + '/'})
    wait_for(lambda: run("const b=[...document.querySelectorAll('aside nav button')].find(x=>x.textContent.trim()==='Stream'); if(!b)return false;b.click();return true"))
    select = "const li=[...document.querySelectorAll('li')].find(x=>x.querySelector('strong')?.textContent==='Windows test scény'); const b=li?.querySelector('button');if(!b)return false;b.click();return true"
    wait_for(lambda: run(select))
    click_history = "const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim()==='Historie scény');if(!b)return false;b.click();return true"
    wait_for(lambda: run(click_history))
    wait_for(lambda: run("const b=document.querySelector('button[aria-label=\"Načíst verzi 1 jako návrh\"]');if(!b)return false;b.click();return true"))
    wait_for(lambda: run("return document.body.innerText.includes('Obsah verze 1 je načtený jako neuložený návrh.')"))
    if json.loads(request(url)[1])['revision'] != 2: raise RuntimeError('Scene changed before confirmation')
    run("window.__originalConfirm=window.confirm;window.confirm=()=>true;const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim()==='Uložit scénu');b.click();return true")
    result = wait_for(lambda: (value if (value := json.loads(request(url)[1]))['revision'] == 3 else None))
    if result['text_layers'][0]['content'] != 'Původní text': raise RuntimeError('Historical scene was not restored')
    run('window.confirm=window.__originalConfirm;delete window.__originalConfirm;return true')
    old = json.loads(request(url + '/revisions/2')[1])
    if old['text_layers'][0]['content'] != 'Novější text': raise RuntimeError('Newer historical revision was changed')
    print(json.dumps({'windows_browser_scene_restore':True,'synthetic_scene':True,'confirmation_simulated':True,
                      'prior_revision_preserved':True}), flush=True)



def stop(process, *, tree=False):
    if process and process.poll() is None:
        if tree:
            # The Windows venv launcher starts the interpreter as a child.
            # Target only this still-running process and its descendants.
            result = subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if result.returncode and process.poll() is None:
                raise RuntimeError('Could not stop the test process tree')
        else:
            process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def descendants(root, parents):
    """Return the launched process and children in a single process snapshot."""
    result = {root}
    for _ in range(len(parents)):
        expanded = result | {pid for pid, parent in parents.items() if parent in result}
        if expanded == result:
            break
        result = expanded
    return result


def process_tree(pid):
    class ProcessEntry(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD),
                    ('heap', ctypes.c_size_t), ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                    ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD),
                    ('name', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        parents = {}
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[entry.pid] = entry.parent
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        if pid not in parents:
            return set()
        return descendants(pid, parents)
    finally:
        kernel.CloseHandle(snapshot)


def app_ready(process):
    if process.poll() is not None:
        raise RuntimeError('The test NewsRS process exited before readiness')
    if not any(listener_owned_by(18765, pid) for pid in process_tree(process.pid)):
        return False
    return json.loads(request(BASE + '/api/v1/health')[1])['service'] == 'newsrs-backend'


class Browser:
    def __init__(self, root):
        path = Path(os.environ['CHROMEWEBDRIVER']) / 'chromedriver.exe'
        if not path.is_file():
            raise RuntimeError('Expected hosted ChromeDriver is missing')
        with closing(socket.socket()) as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        self.base = f'http://127.0.0.1:{port}'
        self.process = subprocess.Popen([str(path), f'--port={port}', '--allowed-ips=127.0.0.1'],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.session = None
        try:
            wait_for(lambda: listener_owned_by(port, self.process.pid) and request(self.base + '/status')[0] == 200)
            result = self.command('POST', '/session', {'capabilities': {'alwaysMatch': {
                'browserName': 'chrome', 'goog:chromeOptions': {'args': [
                    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
                    '--window-size=1920,1080', '--user-data-dir=' + str(root / 'browser-profile')]}}}})
            self.session = result['sessionId']
        except BaseException:
            stop(self.process)
            raise

    def command(self, method, path, payload=None):
        try:
            status, data = request(self.base + path, method, payload, timeout=60 if path == '/session' else 10)
        except urllib.error.HTTPError as error:
            detail = error.read(2048).decode('utf-8', errors='replace')
            raise RuntimeError(f'WebDriver HTTP {error.code}: {detail}') from error
        if status != 200:
            raise RuntimeError('WebDriver request failed')
        return json.loads(data)['value']

    def run(self, method, path, payload=None):
        return self.command(method, '/session/' + self.session + path, payload)

    def element(self, css):
        def find():
            try:
                value = self.run('POST', '/element', {'using': 'css selector', 'value': css})
            except RuntimeError as error:
                if '"error":"no such element"' in str(error):
                    return None
                raise
            return value.get('element-6066-11e4-a52e-4f735466cecf')
        return wait_for(find)

    def click(self, css):
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const element = document.querySelector(arguments[0]);
if (!element || element.disabled) return false;
element.scrollIntoView({ block: 'center', inline: 'nearest' });
const rect = element.getBoundingClientRect();
return rect.width > 0 && rect.height > 0;
''', 'args': [css]}))
        self.run('POST', '/element/' + self.element(css) + '/click', {})

    def click_text(self, text):
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const button = [...document.querySelectorAll('button, summary')].find(element =>
  element.textContent.trim() === arguments[0] && !element.disabled && element.getClientRects().length > 0);
if (!button) return false;
button.scrollIntoView({ block: 'center', inline: 'nearest' });
button.click();
return true;
''', 'args': [text]}))

    def click_aria_label(self, label):
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const button = [...document.querySelectorAll('button[aria-label]')].find(element =>
  element.getAttribute('aria-label') === arguments[0] && !element.disabled &&
  element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden');
if (!button) return false;
button.scrollIntoView({ block: 'center', inline: 'nearest' });
button.click();
return true;
''', 'args': [label]}))

    def click_visible(self, css):
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const element = [...document.querySelectorAll(arguments[0])].find(candidate =>
  candidate.getClientRects().length > 0 && getComputedStyle(candidate).visibility !== 'hidden');
if (!element) return false;
element.scrollIntoView({ block: 'center', inline: 'nearest' });
element.click();
return true;
''', 'args': [css]}))

    def expand_row_for(self, css):
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const target = document.querySelector(arguments[0]);
if (!target) return false;
const row = target.closest('li');
const toggle = row && row.querySelector('button.track-title-button');
if (!toggle) return false;
if (toggle.getAttribute('aria-expanded') !== 'true') toggle.click();
return true;
''', 'args': [css]}))

    def fill(self, css, value):
        if css == '#restore-file':
            element = self.element(css)
            self.run('POST', '/element/' + element + '/value', {'text': value, 'value': list(value)})
            return
        wait_for(lambda: self.run('POST', '/execute/sync', {'script': '''
const element = [...document.querySelectorAll(arguments[0])].find(candidate =>
  !candidate.disabled && !candidate.readOnly && candidate.getClientRects().length > 0 &&
  getComputedStyle(candidate).visibility !== 'hidden');
if (!element) return false;
element.scrollIntoView({ block: 'center', inline: 'nearest' });
const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
const setter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
if (!setter) return false;
element.focus();
const tracker = element._valueTracker;
if (tracker) tracker.setValue(element.value);
setter.call(element, arguments[1]);
element.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: arguments[1] }));
element.dispatchEvent(new Event('change', { bubbles: true }));
return true;
''', 'args': [css, value]}))

    def close(self):
        try:
            if self.session:
                self.run('DELETE', '')
        finally:
            stop(self.process)


def open_model_settings(browser):
    open_settings_area(browser, 3)
    try:
        browser.click_text('Modely a místní engine')
    except RuntimeError as error:
        state = browser.run('POST', '/execute/sync', {'script': '''
return {
  title: document.title,
  visibleText: document.body.innerText.slice(0, 1800),
  settingsAreas: [...document.querySelectorAll('nav[aria-label="Oblasti nastavení"] button')]
    .map(button => ({ text: button.innerText, pressed: button.getAttribute('aria-pressed') })),
  visibleButtons: [...document.querySelectorAll('button')]
    .filter(button => button.getClientRects().length > 0)
    .map(button => button.innerText.trim()).filter(Boolean).slice(0, 30)
};
''', 'args': []})
        raise RuntimeError(f'{error}; settings UI state: {json.dumps(state, ensure_ascii=False)}') from error


def open_settings_area(browser, area_index):
    browser.click_visible('aside nav li:nth-child(6) button')
    wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const items = [...document.querySelectorAll('nav[aria-label="Oblasti nastavení"] button')];
return items.length >= arguments[0] && items[arguments[0] - 1].getClientRects().length > 0;
''', 'args': [area_index]}))
    browser.click_visible(f'nav[aria-label="Oblasti nastavení"] button:nth-child({area_index})')
    wait_for(lambda: browser.run('POST', '/execute/sync', {'script': '''
const button = document.querySelectorAll('nav[aria-label="Oblasti nastavení"] button')[arguments[0] - 1];
return !!button && button.getAttribute('aria-pressed') === 'true';
''', 'args': [area_index]}))


def verify_model_catalog(browser):
    open_model_settings(browser)
    def execute(script): return browser.run('POST', '/execute/sync', {'script': script, 'args': []})
    # The select appears only after the real catalog passed UI validation.
    wait_for(lambda: execute("return [...document.querySelectorAll('section')].some(s=>s.querySelector('h2')?.textContent==='YuE2 3B' && [...s.querySelectorAll('label')].some(l=>l.textContent.includes('Varianta vah') && l.querySelector('select')?.options.length===3))"))
    data=json.loads(request(BASE+'/api/v1/models')[1])
    if len(data['variants'])!=3 or type(data['download']['running']) is not bool:
        raise RuntimeError('Windows model catalog was not valid')
    if execute("return [...document.querySelectorAll('section')].find(s=>s.querySelector('h2')?.textContent==='YuE2 3B')?.textContent.includes('Odpověď serveru není platná.')"):
        raise RuntimeError('The valid Windows model catalog was rejected')
    print(json.dumps({'windows_model_catalog_rendered': True, 'variants':3,
                      'model_download_running':data['download']['running'], 'synthetic_data':True}), flush=True)


def verify_feed_pagination(browser):
    # The server and all 55 added sources live only in the disposable runner.
    for index in range(55):
        status, _ = request(BASE + '/api/v1/feeds', 'POST', {
            'title': f'Zkušební zdroj {index:03}', 'url': f'https://example.org/windows-rss/{index}'})
        if status != 201: raise RuntimeError('Could not create synthetic source')
    browser.run('POST', '/url', {'url': BASE + '/'})
    browser.click('aside nav li:nth-child(2) button')
    def execute(script): return browser.run('POST', '/execute/sync', {'script': script, 'args': []})
    wait_for(lambda: execute("return [...document.querySelectorAll('.feed-list > ul > li')].filter(e=>!e.hidden).length===25"))
    browser.click('.feed-list > ul > li:first-child .selection-rule summary')
    browser.fill('.feed-list > ul > li:first-child .selection-rule textarea', 'rozepsaný návrh')
    execute("[...document.querySelectorAll('.feed-list button')].find(e=>e.textContent==='Další zdroje').click()")
    wait_for(lambda: execute("return document.querySelector('.feed-list > ul > li:first-child').hidden && document.querySelector('.feed-list').textContent.includes('Strana 2 z 3')"))
    execute("[...document.querySelectorAll('.feed-list button')].find(e=>e.textContent==='Předchozí zdroje').click()")
    wait_for(lambda: execute("return !document.querySelector('.feed-list > ul > li:first-child').hidden"))
    if execute("return document.querySelector('.feed-list > ul > li:first-child .selection-rule textarea').value") != 'rozepsaný návrh':
        raise RuntimeError('Feed rule draft did not survive pagination')
    browser.fill('#feed-search', 'Zkušební zdroj 054')
    wait_for(lambda: execute("return document.querySelector('.feed-list').textContent.includes('Filtru odpovídá 1 z 56 zdrojů.')"))
    if execute("return [...document.querySelectorAll('.feed-list > ul > li')].filter(e=>!e.hidden).length") != 1:
        raise RuntimeError('Feed search showed an unexpected number of rows')
    print(json.dumps({'windows_feed_pagination': True, 'filter_searches_all_sources': True,
                      'draft_survives_page_change': True, 'synthetic_sources': 55}), flush=True)


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-ui-', dir=runner) as directory:
        root = Path(directory).resolve()
        env = os.environ.copy()
        env.update({'NEWSRS_DATA_DIR': str(root / 'Data česká'), 'PYTHONUTF8': '1'})
        command = [sys.executable, '-m', 'newsrs.local_ui']
        before = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        if before.returncode != 2 or (root / 'Data česká').exists():
            raise RuntimeError('Missing database preflight did not remain read-only')
        subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=60)
        with closing(socket.socket()) as listener:
            listener.bind(('127.0.0.1', 18765))
        application = browser = None
        log_path = root / 'application.log'
        try:
            with log_path.open('wb') as log:
                application = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                wait_for(lambda: app_ready(application))
                verify_windows_metrics()
                alias_env = {**env, 'NEWSRS_DATA_DIR': str(root / 'Data česká').upper()}
                duplicate = subprocess.run(command, env=alias_env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
                if duplicate.returncode != 2 or 'už s touto databází běží' not in duplicate.stderr.decode('utf-8', errors='replace'):
                    raise RuntimeError('A second launcher was not rejected by the shared data-directory lock')
                migration = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=alias_env,
                                           stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
                if migration.returncode != 2 or 'už s touto databází běží' not in migration.stderr.decode('utf-8', errors='replace'):
                    raise RuntimeError('A migration was not rejected while the application held its lock')
                other = root / 'other-data'
                other.mkdir()
                lock_code = ('from pathlib import Path\nfrom newsrs.app_lock import desktop_lock\n'
                             'import sys\nwith desktop_lock(Path(sys.argv[1])):\n print("other-lock-ok")\n')
                independent = subprocess.run([sys.executable, '-c', lock_code, str(other / 'newsrs.sqlite3')],
                                             env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
                if independent.returncode != 0 or independent.stdout.strip() != b'other-lock-ok':
                    raise RuntimeError('An unrelated data directory was unnecessarily locked')
                print(json.dumps({'same_directory_second_instance_rejected': True,
                                  'migration_while_running_rejected': True,
                                  'different_directory_lock_available': True}), flush=True)
                browser = Browser(root)
                browser.run('POST', '/url', {'url': BASE + '/'})
                browser.element('nav[aria-label="Hlavní navigace"]')
                browser.element('progress[aria-label="CPU"]')
                browser.element('progress[aria-label="RAM · odhad využití"]')
                verify_model_catalog(browser)
                browser.click('aside nav li:nth-child(1) button')
                verify_windows_alerts(browser, root / 'Data česká')
                browser.click('#alert-center button')
                verify_prompt_search(browser)
                verify_scene_revision_restore(browser)
                browser.click('aside nav li:nth-child(2) button')
                browser.click_aria_label('Spravovat zdroje')
                browser.fill('#feed-title', 'Testovací český zdroj')
                browser.fill('#feed-url', RSS)
                browser.click('form.feed-form button[type="submit"]')
                feeds = wait_for(lambda: json.loads(request(BASE + '/api/v1/feeds')[1]) or None)
                if len(feeds) != 1 or feeds[0]['title'] != 'Testovací český zdroj' or feeds[0]['url'] != RSS:
                    raise RuntimeError('Browser did not create the expected source')
                print(json.dumps({'browser_source_created': True, 'real_backend': True}), flush=True)
                browser.click('button[aria-label="Načíst zprávy ze zdroje Testovací český zdroj"]')
                articles = wait_for(lambda: json.loads(request(BASE + '/api/v1/articles')[1]) or None, timeout=35)
                buttons = wait_for(lambda: browser.run('POST', '/elements', {
                    'using': 'xpath', 'value': '//section[contains(@class,"articles-panel")]//button[normalize-space(.)="Vybrat"]'}) or None)
                browser.run('POST', '/element/' + buttons[0]['element-6066-11e4-a52e-4f735466cecf'] + '/click', {})
                selected = wait_for(lambda: json.loads(request(BASE + '/api/v1/articles?decision=selected')[1]) or None)
                if len(selected) != 1:
                    raise RuntimeError('Browser did not select exactly one article')
                selected_id = selected[0]['id']
                # Make only this disposable source due now. The application
                # scheduler itself performs the next public RSS request.
                feed_id = feeds[0]['id']
                status, _ = request(BASE + f'/api/v1/feeds/{feed_id}', 'PATCH', {'refresh_interval_minutes': 5})
                if status != 200: raise RuntimeError('Could not configure the synthetic schedule')
                baseline = json.loads(request(BASE + '/api/v1/feeds')[1])[0]['last_fetched_at']
                if not baseline: raise RuntimeError('First feed refresh was not recorded')
                with closing(sqlite3.connect(root / 'Data česká' / 'newsrs.sqlite3', timeout=10)) as database:
                    updated = database.execute("UPDATE feeds SET next_refresh_at = ? WHERE id = ?",
                                               ('2000-01-01T00:00:00.000000Z', feed_id)).rowcount
                    if updated != 1: raise RuntimeError('Expected one disposable feed')
                    database.commit()
                bulk = browser.element('.articles-panel .bulk-actions input[type="checkbox"]')
                browser.run('POST', f'/element/{bulk}/click', {})
                def scheduled():
                    feed = json.loads(request(BASE + '/api/v1/feeds')[1])[0]
                    if feed['last_refresh_error']: raise RuntimeError('Scheduled public RSS failed')
                    return feed['last_fetched_at'] != baseline
                wait_for(scheduled, timeout=75)
                browser.run('POST', '/execute/sync', {'script': "document.dispatchEvent(new Event('visibilitychange'))", 'args': []})
                wait_for(lambda: browser.run('POST', '/elements', {'using':'xpath', 'value':
                    '//section[@aria-labelledby="articles-title"]//p[contains(.,"Zdroje se mezitím načetly nebo změnily.")]'}) or None)
                if browser.run('GET', f'/element/{bulk}/property/checked') is not True:
                    raise RuntimeError('Scheduled check lost the pending bulk selection')
                browser.run('POST', '/element/' + wait_for(lambda: browser.run('POST', '/elements', {'using':'xpath', 'value':
                    '//section[@aria-labelledby="articles-title"]//button[normalize-space(.)="Obnovit zprávy"]'}) or None)[0]['element-6066-11e4-a52e-4f735466cecf'] + '/click', {})
                def reloaded():
                    current = browser.element('.articles-panel .bulk-actions input[type="checkbox"]')
                    return browser.run('GET', f'/element/{current}/property/checked') is False
                wait_for(reloaded)
                browser.close(); browser = None
                stop(application, tree=True); application = None
            with log_path.open('ab') as log:
                application = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                wait_for(lambda: app_ready(application))
                persisted_feeds = json.loads(request(BASE + '/api/v1/feeds')[1])
                persisted_selected = json.loads(request(BASE + '/api/v1/articles?decision=selected')[1])
                if len(persisted_feeds) != 1 or len(persisted_selected) != 1 or persisted_selected[0]['id'] != selected_id:
                    raise RuntimeError('Source or decision did not persist across restart')
                browser = Browser(root)
                browser.run('POST', '/url', {'url': BASE + '/'})
                verify_feed_pagination(browser)
                browser.close(); browser = None
                print(json.dumps({'ok': True, 'database_preflight_read_only': True,
                    'explicit_migration': True, 'browser_source_created': True, 'public_rss_loaded': True,
                    'article_count': len(articles), 'browser_article_selected': True,
                    'scheduled_public_rss_refreshed': True, 'browser_scheduled_notice': True,
                    'bulk_selection_preserved_then_cleared_on_reload': True,
                    'same_directory_second_instance_rejected': True, 'case_alias_rejected': True,
                    'migration_while_running_rejected': True,
                    'different_directory_lock_available': True, 'lock_released_after_forced_stop': True,
                    'source_and_selection_survived_restart': True, 'port': 18765}), flush=True)
        except BaseException:
            if log_path.is_file():
                print('Application diagnostic tail:\n' + '\n'.join(log_path.read_text(errors='replace').splitlines()[-30:]), file=sys.stderr)
            raise
        finally:
            if browser:
                browser.close()
            stop(application, tree=True)


if __name__ == '__main__':
    main()
