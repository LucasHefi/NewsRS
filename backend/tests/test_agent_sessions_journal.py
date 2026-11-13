from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from newsrs import agent_sessions as journal
from newsrs.agent_sessions_schema import STATEMENTS
from newsrs.local_access import AccessControl


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = create_engine(f'sqlite:///{tmp_path / "journal.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS: connection.exec_driver_sql(statement)
        connection.exec_driver_sql('CREATE TABLE access_events (created_at TEXT, action TEXT, session_ref TEXT)')
    monkeypatch.setattr(journal, '_dataset_tag', lambda: 'a'*64)
    control = AccessControl(b'salt', b'verifier', database=tmp_path/'journal.sqlite3')
    yield engine, control
    engine.dispose()


def apply(engine, function, *args):
    with Session(engine) as session: return function(*args, session)


def test_observe_then_review_and_revoke_once(setup):
    engine, control = setup
    first, own = control.issue(0)
    second, other = control.issue(0)
    observe = journal.Proposal(request_id=str(uuid4()), action='observe')
    assert apply(engine, journal.submit, observe).status == 'approved'
    assert apply(engine, journal.submit, observe).status == 'approved'
    assert apply(engine, journal.claim, observe.request_id)[1]
    assert not apply(engine, journal.claim, observe.request_id)[1]
    observed = apply(engine, journal.execute_claimed, observe.request_id, first, control)
    snap = observed.result.snapshot
    assert {x.id for x in snap.sessions} == {own, other}
    assert first not in observed.model_dump_json() and second not in observed.model_dump_json()
    revoke = journal.Proposal(request_id=str(uuid4()), action='revoke', session_id=other,
                              instance_id=snap.instance_id, revision=snap.revision)
    assert apply(engine, journal.submit, revoke).status == 'pending'
    assert apply(engine, journal.decide, revoke.request_id, True).status == 'approved'
    assert apply(engine, journal.claim, revoke.request_id)[1]
    completed = apply(engine, journal.execute_claimed, revoke.request_id, first, control)
    assert completed.status == 'completed' and completed.result.revocation == 'revoked'
    assert not control.authorized(second)
    assert not apply(engine, journal.claim, revoke.request_id)[1]
    with engine.connect() as connection:
        assert connection.execute(text('SELECT action,session_ref FROM access_events')).all() == [('logout',other)]


def test_stale_snapshot_expiry_policy_and_conflicting_identifier(setup, monkeypatch):
    engine, control = setup
    clock = [1000.0]
    monkeypatch.setattr(journal.time, 'time', lambda: clock[0])
    first, _ = control.issue(0)
    second, other = control.issue(0)
    snap = control.agent_snapshot(first)
    proposal = journal.Proposal(request_id=str(uuid4()), action='revoke',session_id=other,
                                instance_id=snap['instance_id'],revision=snap['revision'])
    apply(engine, journal.submit, proposal)
    with pytest.raises(HTTPException): apply(engine, journal.submit, proposal.model_copy(update={'session_id':'f'*32}))
    apply(engine, journal.decide, proposal.request_id, True)
    control.issue(0)
    assert apply(engine, journal.claim, proposal.request_id)[1]
    assert apply(engine, journal.execute_claimed, proposal.request_id, first, control).result.revocation == 'stale'
    assert control.authorized(second)
    next_proposal = proposal.model_copy(update={'request_id':str(uuid4())})
    apply(engine, journal.submit, next_proposal)
    assert apply(engine, journal.set_policy, 'direct', 0)['revision'] == 1
    assert apply(engine, journal.lookup, next_proposal.request_id).status == 'expired'
    observe = journal.Proposal(request_id=str(uuid4()),action='observe')
    apply(engine, journal.submit, observe); apply(engine, journal.claim, observe.request_id)
    assert apply(engine, journal.execute_claimed, observe.request_id, first, control).result_fresh
    clock[0] += journal.FRESH + 1
    aged = apply(engine, journal.lookup, observe.request_id)
    assert aged.status == 'completed' and aged.result is None and aged.result_fresh is False


def test_interrupted_claim_becomes_uncertain_and_is_not_retried(setup, monkeypatch):
    engine, control = setup
    clock = [1000.0]; monkeypatch.setattr(journal.time, 'time', lambda: clock[0])
    token, _ = control.issue(0)
    request = journal.Proposal(request_id=str(uuid4()),action='observe')
    apply(engine, journal.submit, request)
    assert apply(engine, journal.claim, request.request_id)[1]
    clock[0] += journal.UNCERTAIN + 1
    assert apply(engine, journal.lookup, request.request_id).status == 'uncertain'
    assert not apply(engine, journal.claim, request.request_id)[1]
    assert apply(engine, journal.execute_claimed, request.request_id, token, control).status == 'uncertain'


def test_audit_failure_after_revocation_is_uncertain_never_repeated(setup, monkeypatch):
    engine, control = setup
    clock = [1000.0]; monkeypatch.setattr(journal.time, 'time', lambda: clock[0])
    first, _ = control.issue(0); second, other = control.issue(0)
    snap = control.agent_snapshot(first)
    proposal = journal.Proposal(request_id=str(uuid4()),action='revoke',session_id=other,
                                instance_id=snap['instance_id'],revision=snap['revision'])
    apply(engine,journal.submit,proposal); apply(engine,journal.decide,proposal.request_id,True)
    assert apply(engine,journal.claim,proposal.request_id)[1]
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TRIGGER fail_access BEFORE INSERT ON access_events BEGIN SELECT RAISE(FAIL,'synthetic'); END")
    with pytest.raises(Exception): apply(engine,journal.execute_claimed,proposal.request_id,first,control)
    assert not control.authorized(second)
    clock[0] += journal.UNCERTAIN + 1
    assert apply(engine,journal.lookup,proposal.request_id).status == 'uncertain'
    assert not apply(engine,journal.claim,proposal.request_id)[1]


def test_concurrent_browser_relays_claim_only_once(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    engine, _ = setup
    request = journal.Proposal(request_id=str(uuid4()),action='observe')
    apply(engine,journal.submit,request)
    barrier = Barrier(2)
    def claim():
        barrier.wait(timeout=5)
        return apply(engine,journal.claim,request.request_id)[1]
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _:claim(),range(2)))
    assert sorted(claims) == [False,True]


def test_policy_change_after_claim_prevents_revocation(setup):
    engine, control = setup
    first, _ = control.issue(0); second, other = control.issue(0)
    snap = control.agent_snapshot(first)
    proposal = journal.Proposal(request_id=str(uuid4()),action='revoke',session_id=other,
                                instance_id=snap['instance_id'],revision=snap['revision'])
    apply(engine,journal.set_policy,'direct',0)
    assert apply(engine,journal.submit,proposal).status == 'approved'
    assert apply(engine,journal.claim,proposal.request_id)[1]
    apply(engine,journal.set_policy,'review',1)
    assert apply(engine,journal.execute_claimed,proposal.request_id,first,control).status == 'uncertain'
    assert control.authorized(second)
    assert not apply(engine,journal.claim,proposal.request_id)[1]
