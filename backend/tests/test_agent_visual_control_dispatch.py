from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs import agent_visual_control as control
from newsrs import agent_visual_control_api as api
from newsrs.feeds import session_for_request
from test_agent_visual_control_journal import proposal, setup


def test_local_dispatch_is_one_shot_even_after_failure(tmp_path, monkeypatch):
    _, engine, ordinary, scene = setup(tmp_path, monkeypatch)
    app = FastAPI(); app.include_router(api.router)
    def session_override():
        with Session(engine) as session:
            yield session
    app.dependency_overrides[session_for_request] = session_override
    calls = []
    def failed_after_effect(**kwargs):
        calls.append(kwargs['action'])
        raise RuntimeError('synthetic lost reply after side effect')
    monkeypatch.setattr(api.manager, 'agent_apply_if_current', failed_after_effect)
    request = proposal(scene)
    try:
        with Session(engine) as session: control.submit(request, session)
        with TestClient(app, client=('127.0.0.1', 1234)) as local:
            url = f'/api/v1/agent-visual-control/requests/{request.request_id}'
            assert local.post(url + '/dispatch').json()['status'] == 'pending'
            assert not calls
            assert local.post(url + '/accept').json()['status'] == 'approved'
            with Session(engine) as session: assert control.claim(request.request_id, session)[1]
            first = local.post(url + '/dispatch')
            assert first.status_code == 200 and first.json()['status'] == 'uncertain'
            assert local.post(url + '/dispatch').json() == first.json()
            assert calls == ['start']
    finally:
        ordinary.close(); engine.dispose()
