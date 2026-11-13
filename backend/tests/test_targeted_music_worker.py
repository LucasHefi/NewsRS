from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
from sqlalchemy import func,select
from sqlalchemy.orm import Session
from newsrs.job_queue import JobSpec
from newsrs.models import GenerationJobEvent
from newsrs.yue_worker import YueRuntime
from test_job_queue import fixture_queue


def sequence(engine,identifier):
    with Session(engine) as session:return session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id==identifier))

def setup(tmp_path,monkeypatch):
    _,engine,queue,spec,*_=fixture_queue(tmp_path,monkeypatch)
    proper=JobSpec(spec.lyric_revision_id,'yue2','yue2-3b-q8_0',10,42)
    first,_=queue.enqueue('target-test-1',proper);second,_=queue.enqueue('target-test-2',proper)
    return engine,queue,first,second

def test_targeted_claim_never_selects_other_job(tmp_path,monkeypatch):
    engine,queue,first,second=setup(tmp_path,monkeypatch)
    try:
        seq=sequence(engine,second.id)
        assert queue.claim(engine='yue2',model='yue2-3b-q8_0',job_id=second.id,expected_sequence=seq+1,not_after=time.time()+60) is None
        assert queue.claim(engine='yue2',model='yue2-3b-q8_0',job_id=second.id,expected_sequence=seq,not_after=time.time()-1) is None
        assert queue.claim(job_id=second.id,expected_sequence=seq,not_after=time.time()+60,expected_preference_revision=1) is None
        lease=queue.claim(engine='yue2',model='yue2-3b-q8_0',job_id=second.id,expected_sequence=seq,not_after=time.time()+60)
        assert lease.job.id==second.id and queue.get(first.id).status=='queued'
        assert queue.claim(job_id=second.id,expected_sequence=seq,not_after=time.time()+60) is None
    finally:engine.dispose()

def test_two_targeted_claims_one_winner(tmp_path,monkeypatch):
    engine,queue,first,second=setup(tmp_path,monkeypatch)
    try:
        seq=sequence(engine,second.id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims=list(pool.map(lambda _:queue.claim(job_id=second.id,expected_sequence=seq,not_after=time.time()+60),range(2)))
        assert len([x for x in claims if x is not None])==1 and queue.get(first.id).status=='queued'
    finally:engine.dispose()

def test_targeted_daemon_expiry_and_stale_version(tmp_path,monkeypatch):
    from newsrs import music_daemon
    engine,queue,first,second=setup(tmp_path,monkeypatch)
    runtime=YueRuntime(Path('/unused'),Path('/unused'),Path('/unused'),{})
    calls=[]
    monkeypatch.setattr(music_daemon,'license_acknowledged',lambda _:True)
    monkeypatch.setattr(music_daemon,'selected_runtime',lambda *args:runtime)
    monkeypatch.setattr(music_daemon,'run_one',lambda *args,**kwargs:calls.append(kwargs) or SimpleNamespace(status='idle'))
    try:
        seq=sequence(engine,second.id)
        assert music_daemon.main(second.id,seq,time.time()-1)==0 and not calls
        assert music_daemon.main(second.id,seq+1,time.time()+60)==0 and not calls
        assert music_daemon.main(second.id,seq,time.time()+60,0)==0
        assert calls[0]['target_job']==second.id and calls[0]['expected_sequence']==seq
        assert queue.get(first.id).status=='queued' and queue.get(second.id).status=='queued'
    finally:engine.dispose()

def test_supervisor_targets_one_queued_job_and_publishes_once(tmp_path,monkeypatch):
    import wave
    from newsrs import music_supervisor
    engine,queue,first,second=setup(tmp_path,monkeypatch)
    runtime=YueRuntime(Path('/unused'),Path('/unused'),Path('/unused'),{})
    monkeypatch.setattr(music_supervisor,'verified_files',lambda _:nullcontext({}))
    monkeypatch.setattr(music_supervisor,'verify_unchanged',lambda _:None)
    monkeypatch.setattr(music_supervisor,'_gpu_free_mib',lambda:5000)
    calls=[]
    class Completed:
        class Process:
            def poll(self):return 0
        process=Process()
        def wait(self,_timeout):return 0
        def stop(self):pass
    def start(_files,request,directory):
        calls.append(request)
        with wave.open(str(directory/'song.wav'),'wb') as out:
            out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(b'\x01\x00\x01\x00'*100)
        return Completed()
    monkeypatch.setattr(music_supervisor,'start_verified',start)
    try:
        seq=sequence(engine,second.id);deadline=time.time()+60
        result=music_supervisor.run_one(queue,runtime,tmp_path,target_job=second.id,expected_sequence=seq,not_after=deadline,expected_preference_revision=0)
        assert result.status=='succeeded' and result.job_id==second.id and len(calls)==1
        assert queue.get(first.id).status=='queued' and queue.get(second.id).status=='succeeded'
        assert music_supervisor.run_one(queue,runtime,tmp_path,target_job=second.id,expected_sequence=seq,not_after=deadline,expected_preference_revision=0).status=='idle'
        assert len(calls)==1 and queue.get(first.id).status=='queued'
    finally:engine.dispose()

def test_targeted_daemon_fences_ace_runtime_path(tmp_path,monkeypatch):
    from hashlib import sha256
    from newsrs import music_daemon,acestep_worker,acestep_catalog
    _,engine,queue,spec,*_=fixture_queue(tmp_path,monkeypatch)
    job,_=queue.enqueue('target-ace',JobSpec(spec.lyric_revision_id,'acestep',acestep_worker.MODEL_ID,10,42))
    runtime=acestep_worker.AceRuntime(tmp_path/'synthetic-ace');calls=[]
    monkeypatch.setattr(acestep_catalog,'license_acknowledged',lambda _:True)
    monkeypatch.setattr(acestep_catalog,'selected_runtime',lambda:runtime)
    monkeypatch.setattr(music_daemon,'run_one',lambda *args,**kwargs:calls.append(kwargs) or SimpleNamespace(status='idle'))
    try:
        seq=sequence(engine,job.id);expected=sha256(str(runtime.root).encode('utf-8')).hexdigest()
        assert music_daemon.main(job.id,seq,time.time()+60,None,'0'*64)==0 and not calls
        assert music_daemon.main(job.id,seq,time.time()+60,None,expected)==0 and len(calls)==1
        assert calls[0]['target_job']==job.id and queue.get(job.id).status=='queued'
    finally:engine.dispose()

def test_deadline_rechecked_before_target_transition(tmp_path,monkeypatch):
    from newsrs import job_queue
    engine,queue,first,second=setup(tmp_path,monkeypatch)
    try:
        seq=sequence(engine,second.id);observations=iter([100.0,102.0])
        monkeypatch.setattr(job_queue,'time',SimpleNamespace(time=lambda:next(observations)))
        assert queue.claim(job_id=second.id,expected_sequence=seq,not_after=101.0,expected_preference_revision=0) is None
        assert queue.get(first.id).status=='queued' and queue.get(second.id).status=='queued'
    finally:engine.dispose()
