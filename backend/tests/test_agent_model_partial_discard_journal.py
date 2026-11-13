from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_model_partial_discard as journal,agent_model_partials_context as context
from newsrs.agent_model_partial_discard_schema import STATEMENTS


@pytest.fixture
def setup(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "partial-journal.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    yield engine
    engine.dispose()


def call(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)


def test_review_replay_and_zero_bytes_are_unambiguous(setup):
    engine=setup;request=journal.Proposal(request_id=str(uuid4()),context=context.snapshot('yue2-3b-q8_0'))
    assert call(engine,journal.submit,request).status=='pending'
    assert call(engine,journal.submit,request).status=='pending'
    with pytest.raises(HTTPException):call(engine,journal.submit,request.model_copy(update={'context':request.context.model_copy(update={'observed_at':request.context.observed_at-1})}))
    assert call(engine,journal.decide,request.request_id,True).status=='approved'
    _,nonce=call(engine,journal.claim,request.request_id)
    assert nonce and call(engine,journal.claim,request.request_id)[1] is None
    assert not call(engine,journal.take,request.request_id,'0'*64)[1]
    assert call(engine,journal.take,request.request_id,nonce)[1]
    assert not call(engine,journal.take,request.request_id,nonce)[1]
    completed=call(engine,journal.finish,request.request_id,0)
    assert completed.status=='completed' and completed.removed_bytes==0


def test_stale_initial_snapshot_and_wrong_result_are_rejected(setup,monkeypatch):
    engine=setup;now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    snap=context.snapshot('yue2-3b-q8_0');request=journal.Proposal(request_id=str(uuid4()),context=snap)
    now[0]+=31
    with pytest.raises(HTTPException):call(engine,journal.submit,request)
    now[0]=1000.0;call(engine,journal.submit,request);call(engine,journal.decide,request.request_id,True)
    _,nonce=call(engine,journal.claim,request.request_id);assert call(engine,journal.take,request.request_id,nonce)[1]
    assert call(engine,journal.finish,request.request_id,1).status=='uncertain'
    assert call(engine,journal.claim,request.request_id)[1] is None


def test_interrupted_operation_and_changed_policy_do_not_replay(setup,monkeypatch):
    engine=setup;now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    request=journal.Proposal(request_id=str(uuid4()),context=context.snapshot('yue2-3b-q8_0'))
    call(engine,journal.set_policy,'direct',0);assert call(engine,journal.submit,request).status=='approved'
    _,nonce=call(engine,journal.claim,request.request_id)
    with pytest.raises(HTTPException):call(engine,journal.set_policy,'review',1)
    assert call(engine,journal.take,request.request_id,nonce)[1]
    now[0]+=journal.UNCERTAIN+1
    assert call(engine,journal.lookup,request.request_id).status=='uncertain'
    assert call(engine,journal.finish,request.request_id,0).status=='uncertain'
    assert call(engine,journal.set_policy,'review',1)['revision']==2
