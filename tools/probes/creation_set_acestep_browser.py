#!/usr/bin/env python3
"""Run the experimental ACE-Step UI and GPU worker with disposable data."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient
import uvicorn
from newsrs import music_api
import newsrs
from newsrs.local_ui import mount_web
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu',action='store_true')
    parser.add_argument('--upstream',type=Path,required=True)
    parser.add_argument('--chromium',type=Path,required=True)
    parser.add_argument('--web-root',type=Path,default=Path('frontend/dist'))
    parser.add_argument('--expect-backend-root',type=Path)
    parser.add_argument('--screenshot',type=Path)
    args = parser.parse_args()
    if not args.run_synthetic_gpu or not args.upstream.is_absolute() or not args.chromium.is_absolute():
        parser.error('Specify --run-synthetic-gpu and absolute upstream and Chromium paths.')
    if args.expect_backend_root and (not args.expect_backend_root.is_absolute() or not Path(newsrs.__file__).resolve(strict=True).is_relative_to(args.expect_backend_root.resolve(strict=True))):
        parser.error('The loaded NewsRS backend is not inside the expected package.')
    with tempfile.TemporaryDirectory(prefix='newsrs-ace-ui-') as tmp, patch.dict(os.environ, {
            'NEWSRS_DATA_DIR':tmp, 'NEWSRS_MUSIC_WORKER_MODE':'local'}):
        os.environ.pop('NEWSRS_ACESTEP_ROOT',None)
        root = Path(tmp); upgrade_database(root/'newsrs.sqlite3')
        client = TestClient(app,client=('127.0.0.1',1234))
        def expect(response, status=200):
            if response.status_code != status: raise RuntimeError('Synthetic fixture status '+str(response.status_code))
            return response.json()
        feed = expect(client.post('/api/v1/feeds',json={'title':'Fiktivní zdroj','url':'https://example.org/rss'}),201)
        xml=b'<rss><channel><item><guid>ace-ui</guid><title>Fiktivni zprava</title></item></channel></rss>'
        with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
            expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
        article=expect(client.get('/api/v1/articles'))[0]
        expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
        lyric=expect(client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],
            'title':'Fiktivní píseň','body':'[Verse]\nRáno se město probouzí\nnový den oknem prochází\n'}),201)
        lyric=expect(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
        prompt=expect(client.post('/api/v1/prompts',json={'name':'Fiktivní prompt','instruction':'Napiš krátký text.'}),201)
        style=expect(client.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Fiktivní styl','instruction':'Czech language, melodic pop, clear vocal, piano'}),201)
        creation_set=expect(client.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Fiktivní sada ACE','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id'],'model':'acestep-v15-turbo','duration_seconds':10,'steps':8}),201)
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(64)
        origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin=origin;mount_web(app,args.web_root.resolve(strict=True))
        server=uvicorn.Server(uvicorn.Config(app,log_level='warning',access_log=False,proxy_headers=False,lifespan='off'))
        server_thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);server_thread.start()
        launched=[]; original=music_api.launch_worker; done=threading.Event(); saw_cuda=[]
        def tracked_worker():
            process=original();launched.append(process);return process
        def observe():
            while not done.wait(.2):
                for path in (root/'music-staging').glob('*/worker.log'):
                    try:
                        if b'DiT diffusion via PyTorch (cuda)' in path.read_bytes(): saw_cuda.append(True);return
                    except OSError: pass
        observer=threading.Thread(target=observe,daemon=True);observer.start()
        try:
            deadline=time.monotonic()+30
            while not server.started:
                if not server_thread.is_alive() or time.monotonic()>deadline:raise RuntimeError('Test server failed')
                time.sleep(.05)
            config={'origin':origin,'lyric_id':lyric['id'],'chromium':str(args.chromium),'upstream':str(args.upstream),
                    'screenshot':str(args.screenshot) if args.screenshot else None, 'set_id':creation_set['set_id'], 'set_revision':creation_set['id'], 'style_revision':style['id']}
            with patch.object(music_api,'launch_worker',tracked_worker):
                browser=subprocess.run(['node',str(Path(__file__).with_name('creation_set_acestep_browser.cjs')),json.dumps(config)],
                    capture_output=True,text=True,timeout=420)
            if browser.returncode:
                logs=list((root/'music-staging').glob('*/worker.log'))
                detail=logs[0].read_text(errors='replace')[-4000:] if logs else ''
                raise RuntimeError('Browser failed: '+browser.stderr[-1500:]+'\n'+detail)
            result=json.loads(browser.stdout)
            if not result.get('ok') or len(launched)!=1 or not saw_cuda:
                raise RuntimeError('Worker, browser or CUDA diffusion not confirmed')
            if launched[0].wait(timeout=30)!=0:raise RuntimeError('Worker did not finish cleanly')
            result.update(synthetic_data=True, temporary_data=True, cuda_diffusion_marker_observed=True,
                          user_license_acknowledgment=False, real_network_or_obs=False,
                          backend_from_expected_root=args.expect_backend_root is not None)
            print(json.dumps(result,indent=2,ensure_ascii=False))
        finally:
            for job in client.get('/api/v1/music/jobs').json():
                if job['status'] in ('queued','running'):
                    client.post(f"/api/v1/music/jobs/{job['id']}/cancel")
            for process in launched:
                if process.poll() is None:
                    try: process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        try:process.wait(timeout=15)
                        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=10)
            done.set();observer.join(timeout=3);server.should_exit=True;server_thread.join(timeout=20);listener.close();client.close()
            if server_thread.is_alive():raise RuntimeError('Test server did not stop')


if __name__=='__main__':main()
