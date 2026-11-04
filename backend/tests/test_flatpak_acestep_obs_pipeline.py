"""Verify only the probe's matching synthetic playlist is copied to OBS."""
import importlib.util
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest


PROBES=Path(__file__).resolve().parents[2]/'tools'/'probes'
sys.path.insert(0,str(PROBES))
try:
    spec=importlib.util.spec_from_file_location('flatpak_acestep_browser',PROBES/'flatpak_acestep_browser.py')
    probe=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
finally:
    sys.path.remove(str(PROBES))


JOB='11111111-1111-4111-8111-111111111111'
ENTRY='22222222-2222-4222-8222-222222222222'


def test_approved_playlist_and_matching_artifact_are_copied_into_disposable_snapshot(tmp_path,monkeypatch):
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('CREATE TABLE test_data (v TEXT)');db.execute("INSERT INTO test_data VALUES ('synthetic')")
    (tmp_path/'music-artifacts').mkdir();(tmp_path/'music-artifacts'/f'{JOB}.wav').write_bytes(b'synthetic audio')
    class Client:
        def get(self,path):
            if path=='/api/v1/playlist':return SimpleNamespace(status_code=200,json=lambda:{'entries':[{'approved':True,'id':ENTRY,'artifact_id':JOB}]})
            assert path==f'/api/v1/playlist/entries/{ENTRY}/audio'
            return SimpleNamespace(status_code=200,content=b'synthetic audio')
    roots=[]
    def isolated(root,reference,job_id,entry_id,digest):
        roots.append(root)
        assert root.name.startswith('newsrs-rss-music-')
        assert reference.read_bytes()==b'synthetic audio' and (job_id,entry_id)==(JOB,ENTRY)
        with sqlite3.connect(root/'newsrs.sqlite3') as db:
            assert db.execute('SELECT v FROM test_data').fetchone()==('synthetic',)
        return {'ok':True}
    monkeypatch.setitem(sys.modules,'rss_music_pipeline',SimpleNamespace(test_isolated_obs=isolated))
    assert probe.test_generated_audio_in_isolated_obs(tmp_path,Client(),{'job_id':JOB})=={'ok':True}
    assert len(roots)==1 and not roots[0].exists()


def test_unapproved_playlist_is_rejected_before_obs(tmp_path,monkeypatch):
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('CREATE TABLE playlist_entries (id TEXT)')
    monkeypatch.setitem(sys.modules,'rss_music_pipeline',SimpleNamespace(test_isolated_obs=lambda *_:pytest.fail('OBS was called')))
    client=SimpleNamespace(get=lambda _:SimpleNamespace(status_code=200,json=lambda:{'entries':[{'approved':False,'id':ENTRY,'artifact_id':JOB}]}))
    with pytest.raises(RuntimeError,match='Unexpected synthetic playlist'):
        probe.test_generated_audio_in_isolated_obs(tmp_path,client,{'job_id':JOB})


def test_mismatched_playlist_audio_is_rejected_before_obs(tmp_path,monkeypatch):
    (tmp_path/'music-artifacts').mkdir();(tmp_path/'music-artifacts'/f'{JOB}.wav').write_bytes(b'original')
    class Client:
        def get(self,path):
            if path=='/api/v1/playlist':return SimpleNamespace(status_code=200,json=lambda:{'entries':[{'approved':True,'id':ENTRY,'artifact_id':JOB}]})
            return SimpleNamespace(status_code=200,content=b'different')
    monkeypatch.setitem(sys.modules,'rss_music_pipeline',SimpleNamespace(test_isolated_obs=lambda *_:pytest.fail('OBS was called')))
    with pytest.raises(RuntimeError,match='differs from generated artifact'):
        probe.test_generated_audio_in_isolated_obs(tmp_path,Client(),{'job_id':JOB})


@pytest.mark.parametrize('bad_segment',[False,True])
def test_packaged_hls_compares_audio_and_always_stops(tmp_path,monkeypatch,bad_segment):
    (tmp_path/'music-artifacts').mkdir();(tmp_path/'music-artifacts'/f'{JOB}.wav').write_bytes(b'synthetic audio')
    class Backend:
        def get(self,path):
            if path=='/api/v1/playlist':return SimpleNamespace(status_code=200,json=lambda:{'entries':[{'approved':True,'id':ENTRY,'artifact_id':JOB}]})
            return SimpleNamespace(status_code=200,content=b'synthetic audio')
    responses=[]
    class Http:
        def __enter__(self):return self
        def __exit__(self,*_):return False
        def post(self,url,**_):
            responses.append(url)
            if url.endswith('/start'):return SimpleNamespace(status_code=200,json=lambda:{'status':'running','port':12345})
            if url.endswith('/stop'):return SimpleNamespace(status_code=200,json=lambda:{'status':'stopped'})
            return SimpleNamespace(status_code=200)
        def get(self,url):
            revoked=any(url.endswith('/decision') for url in responses)
            if revoked:return SimpleNamespace(status_code=409)
            if url.endswith('index.m3u8'):
                return SimpleNamespace(status_code=200,text=f'#EXTM3U\n/hls/1/0/{JOB}.ts\n')
            return SimpleNamespace(status_code=200,content=b'wrong' if bad_segment else b'encoded')
    monkeypatch.setattr(probe.httpx,'Client',lambda **_:Http())
    monkeypatch.setattr(probe.subprocess,'run',lambda *args,**kwargs:SimpleNamespace(stdout=b'encoded'))
    args=(tmp_path,Backend(),{'job_id':JOB},'http://127.0.0.1:9876',ENTRY,['flatpak'],{})
    if bad_segment:
        with pytest.raises(RuntimeError,match='differs from independent'):
            probe.test_generated_audio_in_flatpak_hls(*args)
    else:
        result=probe.test_generated_audio_in_flatpak_hls(*args)
        assert result['independent_encoding_matches'] and result['revoked_segment_status']==409
    assert responses[-1].endswith('/api/v1/obs/hls-bridge/stop')
