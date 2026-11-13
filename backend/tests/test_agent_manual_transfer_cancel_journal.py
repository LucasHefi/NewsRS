from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_manual_transfer_cancel as journal
from newsrs.agent_manual_transfer_cancel_schema import STATEMENTS


@pytest.fixture
def engine(tmp_path,monkeypatch):
    result=create_engine(f'sqlite:///{tmp_path / "manual-transfer.sqlite3"}')
    with result.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    yield result
    result.dispose()


def call(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)


def proposal():return journal.Proposal(request_id=str(uuid4()),transfer_id='a'*32,operation='download',model='yue2-3b-q8_0')


def test_review_uuid_and_one_shot_dispatch(engine):
    request=proposal()
    assert call(engine,journal.submit,request).status=='pending'
    assert call(engine,journal.submit,request).status=='pending'
    with pytest.raises(HTTPException):call(engine,journal.submit,request.model_copy(update={'transfer_id':'b'*32}))
    assert call(engine,journal.decide,request.request_id,True).status=='approved'
    _,nonce=call(engine,journal.claim,request.request_id)
    assert nonce and call(engine,journal.claim,request.request_id)[1] is None
    assert not call(engine,journal.take,request.request_id,'0'*64)[1]
    assert call(engine,journal.take,request.request_id,nonce)[1]
    assert not call(engine,journal.take,request.request_id,nonce)[1]
    assert call(engine,journal.finish,request.request_id,'requested').result=='requested'
    assert call(engine,journal.finish,request.request_id,'requested').status=='completed'


def test_policy_change_and_interrupted_result(engine,monkeypatch):
    now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    call(engine,journal.set_policy,'direct',0);request=proposal()
    assert call(engine,journal.submit,request).status=='approved'
    _,nonce=call(engine,journal.claim,request.request_id)
    with pytest.raises(HTTPException):call(engine,journal.set_policy,'review',1)
    assert call(engine,journal.take,request.request_id,nonce)[1]
    now[0]+=journal.UNCERTAIN+1
    assert call(engine,journal.lookup,request.request_id).status=='uncertain'
    assert call(engine,journal.finish,request.request_id,'requested').status=='uncertain'
    assert call(engine,journal.set_policy,'review',1)['revision']==2


def test_metadata_validation_rejects_bad_dispatch_hash(engine):
    import sqlite3
    request=proposal();call(engine,journal.submit,request);call(engine,journal.decide,request.request_id,True)
    _,nonce=call(engine,journal.claim,request.request_id)
    with sqlite3.connect(engine.url.database) as db:
        db.row_factory=sqlite3.Row;journal.validate_backup(db)
        db.execute("UPDATE agent_manual_transfer_cancel_requests SET dispatch_hash='invalid' WHERE id=?",(request.request_id,))
        with pytest.raises(ValueError):journal.validate_backup(db)
        db.rollback()
    assert call(engine,journal.take,request.request_id,nonce)[1]
