from uuid import uuid4

from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_audio_api,agent_model_partial_discard as journal,agent_model_partials_context as partials
from newsrs.agent_model_partial_discard_agent_api import router
from newsrs.agent_model_partial_discard_schema import STATEMENTS
from newsrs.feeds import session_for_request


def test_agent_router_separates_read_and_discard_scopes(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "partial-agent.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    def authorized(request,scope):
        if request.headers.get('authorization')!={'model_partial_read':'read','model_partial_discard':'discard'}[scope]:raise HTTPException(403,'denied')
    monkeypatch.setattr(agent_audio_api,'_authorized',authorized)
    app=FastAPI();app.include_router(router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    client=TestClient(app)
    try:
        data={'request_id':str(uuid4()),'context':partials.snapshot('yue2-3b-q8_0').model_dump(mode='json')}
        assert client.get('/api/v1/model-partial-discard/policy',headers={'Authorization':'discard'}).status_code==403
        assert client.post('/api/v1/model-partial-discard/requests',json=data,headers={'Authorization':'read'}).status_code==403
        assert client.post('/api/v1/model-partial-discard/requests',json=data,headers={'Authorization':'discard'}).json()['status']=='pending'
        assert client.get('/api/v1/model-partial-discard/requests/'+data['request_id'],headers={'Authorization':'read'}).json()['proposal']==data
    finally:client.close();engine.dispose()
