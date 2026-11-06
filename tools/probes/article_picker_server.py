"""Serve disposable synthetic data for article_picker_browser.cjs only."""
from pathlib import Path
import os,socket,sys,asyncio,threading
root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
sys.path[:0]=[str(backend),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.rss_fetch import FeedResponse
from newsrs.llm_contract import ProviderResult
import newsrs
from newsrs.article_revisions import snapshot, latest_revision
from newsrs.agent_audio_api import app as agent_app
from fastapi.testclient import TestClient
from uuid import uuid4
from newsrs.models import Article, ArticleDecision, LyricGeneration, utc_now
from sqlalchemy import select, text
from sqlalchemy.orm import Session
import uvicorn
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
 raise SystemExit('Expected --disposable-test-data and an empty test directory.')
data=Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
 raise SystemExit('Expected an absolute, existing and empty test directory.')
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():
 raise SystemExit('Expected backend or web build is unavailable.')
mp=MonkeyPatch();_,engine,queue,spec,client,*_=fixture_queue(data,mp)
feed=client.post('/api/v1/feeds',json={'title':'Archiv','url':'https://example.net/rss'}).json()
items=[]
for i in range(260):
 title='Archiv A starsi zdroj' if i==258 else 'Archiv B druhy zdroj' if i==259 else f'Beznyi podklad {i:03}'
 year=2000 if i>=258 else 2026
 items.append(f'<item><guid>{i}</guid><title>{title}</title><description>Souhrn {i}</description><pubDate>Sat, 01 Jan {year} 12:00:00 GMT</pubDate></item>')
xml=('<rss><channel>'+''.join(items)+'</channel></rss>').encode()
mp.setattr('newsrs.refresh.fetch_feed',lambda url,**kw: FeedResponse(200,xml,None,None,url))
r=client.post(f"/api/v1/feeds/{feed['id']}/refresh");assert r.status_code==200,r.text
ids=[]
for offset in (0,200):ids.extend(x['id'] for x in client.get(f"/api/v1/articles?feed_id={feed['id']}&limit=200&offset={offset}").json())
assert len(ids)==260
for i in range(0,len(ids),100):
 r=client.post('/api/v1/articles/decisions',json={'decision':'selected','article_ids':ids[i:i+100]});assert r.status_code==200,r.text
r=client.post('/api/v1/prompts',json={'name':'Zkusebni prompt','instruction':'Napis fiktivni sloku.'});assert r.status_code==201,r.text
delay_generation = False
generation_started = threading.Event()
generation_release = threading.Event()
class Provider:
 async def generate(self,request):
  if delay_generation:
   generation_started.set()
   if not await asyncio.to_thread(generation_release.wait, 15): raise RuntimeError('Synthetic provider timeout')
  return ProviderResult('Zkusebni sloka','fake-model',30,10)
mp.setattr('newsrs.lyric_generation.make_provider',lambda _:Provider())

@app.post('/__synthetic_test__/generation-arm')
def arm_generation():
 global delay_generation
 generation_started.clear(); generation_release.clear(); delay_generation = True
 return {'armed':True}

@app.get('/__synthetic_test__/generation-status')
def generation_status(): return {'started':generation_started.is_set()}

@app.post('/__synthetic_test__/generation-release')
def release_generation():
 generation_release.set()
 return {'released':True}
mp.setenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN','z'*43)
agent=TestClient(agent_app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234))

@app.post('/__synthetic_test__/interrupted-generation/{generation_id}')
def synthetic_interrupted_generation(generation_id: str):
 with Session(engine) as session:
  source=session.get(LyricGeneration,generation_id)
  if source is None or source.status!='completed':raise ValueError('Expected disposable completed generation.')
  record=LyricGeneration(request_key=str(uuid4()),request_hash='a'*64,article_revision_id=source.article_revision_id,
   selection_decision_id=source.selection_decision_id,prompt_revision_id=source.prompt_revision_id,prompt_name=source.prompt_name,
   status='interrupted',provider=source.provider,model_requested=source.model_requested,endpoint=source.endpoint,
   system_instruction=source.system_instruction,source_message=source.source_message,output_limit=source.output_limit,
   timeout_seconds=source.timeout_seconds,failure_code='restore_interrupted')
  session.add(record);session.commit();return {'id':record.id}

@app.post('/__synthetic_test__/agent-lyric/{article_id}')
def synthetic_agent_lyric(article_id: str):
 with Session(engine) as session:
  article=session.get(Article,article_id)
  if article is None or article.feed_id != feed['id']:raise ValueError('Only the disposable synthetic feed is permitted.')
  revision=latest_revision(session,article_id)
  revision_id=revision.id
 headers={'Authorization':'Bearer '+'z'*43}
 created=agent.post('/api/v1/lyrics',headers=headers,json={'request_key':str(uuid4()),'article_id':article_id,
  'article_revision_id':revision_id,'title':'Text z agentního API','body':'Původní testovací sloka'})
 assert created.status_code==200,created.text
 result=created.json();updated=agent.post(f"/api/v1/lyrics/{result['document_id']}/revisions",headers=headers,
  json={'expected_revision_id':result['original_revision_id'],'title':'Text z agentního API','body':'Upravená testovací sloka'})
 assert updated.status_code==200 and updated.json()['changed'],updated.text
 return {'id':result['document_id']}

@app.post('/__synthetic_test__/revise/{article_id}')
def revise_synthetic_article(article_id: str):
 with Session(engine) as session:
  session.execute(text('BEGIN IMMEDIATE'))
  article=session.get(Article,article_id)
  if article is None or article.feed_id != feed['id']:
   raise ValueError('Only the disposable synthetic feed is permitted.')
  article.summary='Aktualizovany fiktivni souhrn';article.published_at=utc_now()
  revision=snapshot(session,article)
  previous=session.scalar(select(ArticleDecision).where(ArticleDecision.article_id==article.id).order_by(ArticleDecision.sequence.desc()).limit(1))
  session.add(ArticleDecision(article_id=article.id,revision_id=revision.id,sequence=previous.sequence+1,decision='selected'))
  session.commit()
 return {'ok':True}

listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,web)
print(origin,flush=True)
try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:engine.dispose();mp.undo()
