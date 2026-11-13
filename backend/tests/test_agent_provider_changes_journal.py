from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from newsrs import agent_provider_changes as journal
from newsrs.agent_provider_changes_schema import STATEMENTS


@pytest.fixture
def database(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "credentials-journal.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS: connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    yield engine
    engine.dispose()


def apply(engine,function,*args):
    with Session(engine) as session:return function(*args,session)


def test_review_deduplication_and_one_time_capability(database):
    request=journal.Proposal(request_id=str(uuid4()),provider='openai',action='save',expected_identity='b'*64)
    assert apply(database,journal.submit,request).status=='pending'
    assert apply(database,journal.submit,request).status=='pending'
    with pytest.raises(HTTPException): apply(database,journal.submit,request.model_copy(update={'provider':'anthropic'}))
    assert apply(database,journal.decide,request.request_id,True).status=='approved'
    receipt,nonce=apply(database,journal.claim,request.request_id)
    assert receipt.status=='executing' and nonce and nonce not in receipt.model_dump_json()
    assert apply(database,journal.claim,request.request_id)[1] is None
    assert not apply(database,journal.take,request.request_id,'0'*64)[1]
    assert apply(database,journal.take,request.request_id,nonce)[1]
    assert not apply(database,journal.take,request.request_id,nonce)[1]
    assert apply(database,journal.finish,request.request_id,'saved').status=='completed'
    assert apply(database,journal.finish,request.request_id,'saved').status=='completed'
    with database.connect() as connection:
        row=connection.execute(text('SELECT input_json,dispatch_hash FROM agent_provider_change_requests')).one()
        assert nonce not in repr(row) and 'secret' not in repr(row).lower()


def test_policy_changes_and_interrupted_dispatch_are_safe(database,monkeypatch):
    now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    request=journal.Proposal(request_id=str(uuid4()),provider='anthropic',action='delete',expected_identity='c'*64)
    apply(database,journal.set_policy,'delete','direct',0)
    assert apply(database,journal.submit,request).status=='approved'
    _,nonce=apply(database,journal.claim,request.request_id)
    with pytest.raises(HTTPException):apply(database,journal.set_policy,'delete','review',1)
    assert apply(database,journal.take,request.request_id,nonce)[1]
    now[0]+=journal.UNCERTAIN+1
    assert apply(database,journal.lookup,request.request_id).status=='uncertain'
    assert apply(database,journal.finish,request.request_id,'deleted').status=='uncertain'
    assert not apply(database,journal.take,request.request_id,nonce)[1]
    assert apply(database,journal.set_policy,'delete','review',1)['revision']==2


def test_result_must_match_proposed_action(database):
    request=journal.Proposal(request_id=str(uuid4()),provider='openai',action='save',expected_identity='d'*64)
    apply(database,journal.submit,request);apply(database,journal.decide,request.request_id,True)
    _,nonce=apply(database,journal.claim,request.request_id);apply(database,journal.take,request.request_id,nonce)
    assert apply(database,journal.finish,request.request_id,'deleted').status=='uncertain'


def test_backup_validation_rejects_secret_fields_and_bad_capability(database):
    import sqlite3
    request=journal.Proposal(request_id=str(uuid4()),provider='openai',action='save',expected_identity='e'*64)
    apply(database,journal.submit,request);apply(database,journal.decide,request.request_id,True)
    _,nonce=apply(database,journal.claim,request.request_id)
    with sqlite3.connect(database.url.database) as db:
        db.row_factory=sqlite3.Row
        journal.validate_backup(db)
        db.execute("UPDATE agent_provider_change_requests SET dispatch_hash='invalid' WHERE id=?",(request.request_id,))
        with pytest.raises(ValueError):journal.validate_backup(db)
        db.rollback()
        row=db.execute('SELECT input_json FROM agent_provider_change_requests WHERE id=?',(request.request_id,)).fetchone()
        import json
        contaminated=json.loads(row['input_json']);contaminated['key']='synthetic-secret'
        db.execute('UPDATE agent_provider_change_requests SET input_json=? WHERE id=?',(json.dumps(contaminated),request.request_id))
        with pytest.raises(ValueError):journal.validate_backup(db)
        db.rollback()
    assert apply(database,journal.take,request.request_id,nonce)[1]
