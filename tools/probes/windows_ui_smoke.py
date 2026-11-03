#!/usr/bin/env python3
"""Exercise NewsRS with a real browser on a disposable hosted Windows runner.

All data and the browser profile are newly created below RUNNER_TEMP. The
single public RSS read uses no account, credentials, or user content.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from windows_obs_vst2 import listener_owned_by

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = 'http://127.0.0.1:18765'
RSS = 'https://www.irozhlas.cz/rss/irozhlas/sportovni-zpravy'


def request(url, method='GET', payload=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'Content-Type': 'application/json'} if data is not None else {})
    with OPENER.open(req, timeout=10) as response:
        raw = response.read(2 * 1024 * 1024)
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


def stop(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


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
        status, data = request(self.base + path, method, payload)
        if status != 200:
            raise RuntimeError('WebDriver request failed')
        return json.loads(data)['value']

    def run(self, method, path, payload=None):
        return self.command(method, '/session/' + self.session + path, payload)

    def element(self, css):
        def find():
            value = self.run('POST', '/element', {'using': 'css selector', 'value': css})
            return value.get('element-6066-11e4-a52e-4f735466cecf')
        return wait_for(find)

    def click(self, css):
        self.run('POST', '/element/' + self.element(css) + '/click', {})

    def fill(self, css, value):
        element = self.element(css)
        self.run('POST', '/element/' + element + '/value', {'text': value})

    def close(self):
        try:
            if self.session:
                self.run('DELETE', '')
        finally:
            stop(self.process)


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
                wait_for(lambda: application.poll() is None and listener_owned_by(18765, application.pid)
                         and json.loads(request(BASE + '/api/v1/health')[1])['service'] == 'newsrs-backend')
                browser = Browser(root)
                browser.run('POST', '/url', {'url': BASE + '/'})
                browser.element('aside[aria-label="Hlavní navigace"]')
                browser.click('aside nav li:nth-child(2) button')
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
                browser.close(); browser = None
                stop(application); application = None
            with log_path.open('ab') as log:
                application = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                wait_for(lambda: application.poll() is None and listener_owned_by(18765, application.pid)
                         and request(BASE + '/api/v1/health')[0] == 200)
                persisted_feeds = json.loads(request(BASE + '/api/v1/feeds')[1])
                persisted_selected = json.loads(request(BASE + '/api/v1/articles?decision=selected')[1])
                if len(persisted_feeds) != 1 or len(persisted_selected) != 1 or persisted_selected[0]['id'] != selected_id:
                    raise RuntimeError('Source or decision did not persist across restart')
                print(json.dumps({'ok': True, 'database_preflight_read_only': True,
                    'explicit_migration': True, 'browser_source_created': True, 'public_rss_loaded': True,
                    'article_count': len(articles), 'browser_article_selected': True,
                    'source_and_selection_survived_restart': True, 'port': 18765}), flush=True)
        except BaseException:
            if log_path.is_file():
                print('Application diagnostic tail:\n' + '\n'.join(log_path.read_text(errors='replace').splitlines()[-30:]), file=sys.stderr)
            raise
        finally:
            if browser:
                browser.close()
            stop(application)


if __name__ == '__main__':
    main()
