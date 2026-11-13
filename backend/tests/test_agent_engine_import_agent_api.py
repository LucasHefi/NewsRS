from uuid import uuid4

from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_audio_api,agent_engine_import as journal,agent_engine_import_context as engine_context
from newsrs.agent_engine_import_agent_api import router
from newsrs.agent_engine_import_schema import STATEMENTS
from newsrs.feeds import session_for_request
from test_engine_install import installed_fixture


def test_agent_router_separates_read_and_import_scopes(tmp_path,monkeypatch,installed_fixture):
    engine=create_engine(f'sqlite:///{tmp_path / "engine-agent.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    def authorized(request,scope):
        if request.headers.get('authorization')!={'engine_import_read':'read','engine_import':'import'}[scope]:raise HTTPException(403,'denied')
    monkeypatch.setattr(agent_audio_api,'_authorized',authorized)
    app=FastAPI();app.include_router(router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    client=TestClient(app)
    try:
        data={'request_id':str(uuid4()),'context':engine_context.snapshot().model_dump(mode='json')}
        assert client.get('/api/v1/engine-import/policy',headers={'Authorization':'import'}).status_code==403
        assert client.post('/api/v1/engine-import/requests',json=data,headers={'Authorization':'read'}).status_code==403
        assert client.post('/api/v1/engine-import/requests',json=data,headers={'Authorization':'import'}).json()['status']=='pending'
        assert client.get('/api/v1/engine-import/requests/'+data['request_id'],headers={'Authorization':'read'}).json()['proposal']==data
    finally:client.close();engine.dispose()
