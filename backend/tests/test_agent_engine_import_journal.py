from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_engine_import as journal,agent_engine_import_context as context
from newsrs.agent_engine_import_schema import STATEMENTS
from test_engine_install import installed_fixture


@pytest.fixture
def engine(tmp_path,monkeypatch,installed_fixture):
    result=create_engine(f'sqlite:///{tmp_path / "engine-import-journal.sqlite3"}')
    with result.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    yield result
    result.dispose()


def call(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)


def request():return journal.Proposal(request_id=str(uuid4()),context=context.snapshot())


def test_review_one_shot_and_distinct_uuid(engine):
    proposal=request();assert call(engine,journal.submit,proposal).status=='pending'
    assert call(engine,journal.submit,proposal).status=='pending'
    with pytest.raises(HTTPException):call(engine,journal.submit,proposal.model_copy(update={'context':proposal.context.model_copy(update={'source_bytes':proposal.context.source_bytes+1})}))
    call(engine,journal.decide,proposal.request_id,True)
    _,nonce=call(engine,journal.claim,proposal.request_id)
    assert nonce and call(engine,journal.claim,proposal.request_id)[1] is None
    assert not call(engine,journal.take,proposal.request_id,'0'*64)[1]
    assert call(engine,journal.take,proposal.request_id,nonce)[1]
    assert not call(engine,journal.take,proposal.request_id,nonce)[1]
    assert call(engine,journal.finish,proposal.request_id,True).created is True
    assert call(engine,journal.finish,proposal.request_id,True).status=='completed'


def test_stale_observation_interrupted_result_and_concurrency(engine,monkeypatch):
    now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    first=request();now[0]+=31
    with pytest.raises(HTTPException):call(engine,journal.submit,first)
    now[0]=1000.0;call(engine,journal.submit,first);call(engine,journal.decide,first.request_id,True)
    _,nonce=call(engine,journal.claim,first.request_id)
    second=request();call(engine,journal.submit,second);call(engine,journal.decide,second.request_id,True)
    with pytest.raises(HTTPException):call(engine,journal.claim,second.request_id)
    with pytest.raises(HTTPException):call(engine,journal.set_policy,'direct',0)
    assert call(engine,journal.take,first.request_id,nonce)[1]
    now[0]+=journal.UNCERTAIN+1
    assert call(engine,journal.lookup,first.request_id).status=='uncertain'
    assert call(engine,journal.finish,first.request_id,True).status=='uncertain'
    assert call(engine,journal.claim,first.request_id)[1] is None
