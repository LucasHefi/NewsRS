from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
from newsrs.models import PromptTemplate, PromptRevision, MusicStyle, MusicStyleRevision, CreationSet, CreationSetRevision


def test_large_libraries_and_version_history_remain_addressable(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));database=tmp_path/'newsrs.sqlite3';upgrade_database(database)
    engine=create_sqlite_engine(database)
    try:
        with Session(engine) as session:
            for index in range(205):
                prompt=PromptTemplate(id=str(uuid4()),name=f'Prompt {index:03}',enabled=True)
                style=MusicStyle(id=str(uuid4())); creation=CreationSet(id=str(uuid4()))
                session.add_all([prompt,style,creation]);session.flush()
                prev=PromptRevision(template_id=prompt.id,sequence=1,instruction=f'Pokyn {index:03}')
                srev=MusicStyleRevision(style_id=style.id,sequence=1,name=f'Styl {index:03}',description='',instruction='Původní',enabled=True)
                session.add_all([prev,srev]);session.flush()
                if index==204:
                    for seq in range(2,26):
                        srev=MusicStyleRevision(style_id=style.id,sequence=seq,name=f'Styl {index:03}',description='',instruction=f'Verze {seq}',enabled=True)
                        session.add(srev)
                    session.flush()
                for seq in range(1,26 if index==204 else 2):
                    session.add(CreationSetRevision(set_id=creation.id,sequence=seq,name=f'Sada {index:03}',description='',enabled=True,
                        prompt_revision_id=prev.id,style_revision_id=srev.id,lyric_style='',output_limit=1024,timeout_seconds=60,
                        model='yue2-3b-q8_0',duration_seconds=45,steps=32,seed=42,prevent_early_end=False))
                if index==204:last_set=creation.id;last_style=style.id
            session.commit()
        api=TestClient(app)
        for path,prefix in [('/api/v1/music/styles','Styl'),('/api/v1/creation-sets','Sada'),('/api/v1/prompts','Prompt')]:
            pages=[api.get(path,params={'limit':50,'offset':offset}) for offset in (0,50,100,150,200)]
            assert all(page.status_code==200 for page in pages)
            rows=[row for page in pages for row in page.json()]
            assert len(rows)==205 and [row['name'] for row in rows]==[f'{prefix} {i:03}' for i in range(205)]
            assert api.get(path,params={'limit':51,'offset':200}).json()[-1]['name']==f'{prefix} 204'
        for path in (f'/api/v1/music/styles/{last_style}/revisions',f'/api/v1/creation-sets/{last_set}/revisions'):
            first=api.get(path,params={'limit':21,'offset':0}).json();second=api.get(path,params={'limit':21,'offset':20}).json()
            assert [row['sequence'] for row in first[:20]+second]==list(range(25,0,-1))
        selected=api.get('/api/v1/creation-sets/'+last_set).json()
        prepared=api.post('/api/v1/creation-sets/'+last_set+'/prepare',json={'expected_revision_id':selected['id']})
        assert prepared.status_code==200 and prepared.json()['prompt']['name']=='Prompt 204' and prepared.json()['style']['sequence']==25
    finally:engine.dispose()
