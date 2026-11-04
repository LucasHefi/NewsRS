#!/usr/bin/env python3
"""Check the previously packaged worker cannot consume new length-mode jobs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from fastapi.testclient import TestClient
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.music_watch import pending
from newsrs.rss_fetch import FeedResponse

OLD = '''import json,sys\nfrom pathlib import Path\nfrom newsrs.db import create_sqlite_engine\nfrom newsrs.job_queue import JobQueue\nfrom newsrs.music_watch import pending\np=Path(sys.argv[1]); e=create_sqlite_engine(p)\nr=JobQueue(e).claim(engine="yue2",model="yue2-3b-q8_0")\nprint(json.dumps({"pending":pending(p),"claimed":r.job.id if r else None}))\ne.dispose()'''

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local',action='store_true')
    parser.add_argument('--old-deb',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_local: parser.error('Use --run-synthetic-local')
    package=args.old_deb.resolve(strict=True)
    if hashlib.sha256(package.read_bytes()).hexdigest()!=args.expected_sha256: parser.error('Package hash mismatch')
    with tempfile.TemporaryDirectory(prefix='newsrs-old-worker-') as tmp:
        root=Path(tmp); data=root/'data'; data.mkdir(mode=0o700); extracted=root/'package'; extracted.mkdir()
        subprocess.run(['dpkg-deb','--extract',str(package),str(extracted)],check=True)
        os.environ['NEWSRS_DATA_DIR']=str(data); database=data/'newsrs.sqlite3'; upgrade_database(database)
        engine=create_sqlite_engine(database)
        try:
            with TestClient(app) as client:
                def expect(response, code=200):
                    if response.status_code != code: raise RuntimeError(f'Unexpected API {response.status_code}')
                    return response.json()
                feed=expect(client.post('/api/v1/feeds',json={'title':'Fiktivní','url':'https://example.org/rss'}),201)
                xml=b'<rss><channel><item><guid>1</guid><title>Test</title></item></channel></rss>'
                with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
                    expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
                article=expect(client.get('/api/v1/articles'))[0]
                expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
                lyric=expect(client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],'title':'Test','body':'Fiktivní text'}),201)
                lyric=expect(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
                queue=JobQueue(engine); variant=JobSpec(lyric['current']['id'],'yue2','yue2-3b-q8_0',45,42,prevent_early_end=True)
                new,_=queue.enqueue(str(uuid4()),variant)
                env={'HOME':str(root),'PATH':'/usr/bin:/bin','PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1',
                     'PYTHONPATH':str(extracted/'usr/lib/newsrs-prototype/python')}
                def old():
                    r=subprocess.run(['/usr/bin/python3.14','-s','-c',OLD,str(database)],env=env,capture_output=True,text=True,check=True,timeout=20)
                    return json.loads(r.stdout)
                assert pending(database) is True
                first=old(); assert first=={'pending':False,'claimed':None}
                ordinary,_=queue.enqueue(str(uuid4()),JobSpec(lyric['current']['id'],'yue2','yue2-3b-q8_0',45,42))
                second=old(); assert second['claimed']==ordinary.id
                current=queue.claim(engine='yue2',model='yue2-3b-q8_0')
                assert current and current.job.id==new.id and current.job.prevent_early_end is True
                print(json.dumps({'ok':True,'old_deb_sha256':args.expected_sha256,'old_worker_skips_new_mode':True,
                                  'old_worker_claims_ordinary_job':True,'current_worker_claims_new_mode':True,
                                  'synthetic_database':True,'no_gpu_or_obs_started':True}))
        finally: engine.dispose()

if __name__=='__main__': main()
