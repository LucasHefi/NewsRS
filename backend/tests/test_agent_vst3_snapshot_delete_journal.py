from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_vst3_snapshot_context as context,agent_vst3_snapshot_delete as journal
from newsrs.agent_vst3_snapshot_delete_schema import STATEMENTS
from test_vst3_snapshot_cleanup import setup,orphan


@pytest.fixture
def engine(setup,monkeypatch):
    data,_,_=setup;result=create_engine(f'sqlite:///{data / "snapshot-journal.sqlite3"}')
    with result.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    yield result
    result.dispose()


def call(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)


def request(setup):
    data,_,_=setup;folder=orphan(data)
    return journal.Proposal(request_id=str(uuid4()),context=context.snapshot(context.SnapshotInput(name=folder.name,token='a'*32)))


def test_review_uuid_and_single_use(engine,setup):
    proposal=request(setup)
    assert call(engine,journal.submit,proposal).status=='pending'
    assert call(engine,journal.submit,proposal).status=='pending'
    with pytest.raises(HTTPException):call(engine,journal.submit,proposal.model_copy(update={'context':proposal.context.model_copy(update={'identity':'b'*64})}))
    call(engine,journal.decide,proposal.request_id,True);_,nonce=call(engine,journal.claim,proposal.request_id)
    assert nonce and not call(engine,journal.take,proposal.request_id,'0'*64)[1]
    assert call(engine,journal.take,proposal.request_id,nonce)[1] and not call(engine,journal.take,proposal.request_id,nonce)[1]
    assert call(engine,journal.finish,proposal.request_id,True).removed is True
    assert call(engine,journal.claim,proposal.request_id)[1] is None


def test_expiry_policy_and_uncertain_result(engine,setup,monkeypatch):
    now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0]);proposal=request(setup)
    now[0]+=31
    with pytest.raises(HTTPException):call(engine,journal.submit,proposal)
    now[0]=1000.0;call(engine,journal.set_policy,'direct',0);call(engine,journal.submit,proposal)
    _,nonce=call(engine,journal.claim,proposal.request_id)
    with pytest.raises(HTTPException):call(engine,journal.set_policy,'review',1)
    assert call(engine,journal.take,proposal.request_id,nonce)[1]
    now[0]+=journal.UNCERTAIN+1
    assert call(engine,journal.lookup,proposal.request_id).status=='uncertain'
    assert call(engine,journal.finish,proposal.request_id,True).status=='uncertain'
