#!/usr/bin/env python3
"""Test extracted DEB's HLS bridge with disposable synthetic audio on Linux.

No installation, OBS, physical audio device, model or external stream is used.
The HLS listener is loopback-only and is stopped before the test exits.
"""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile


RUNNER = r'''
import hashlib, json, math, os, re, socket, struct, subprocess, time, wave
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.obs_hls_runtime import manager
from newsrs.rss_fetch import FeedResponse
import httpx

root=Path(os.environ['NEWSRS_DATA_DIR'])
engine=create_sqlite_engine(root/'newsrs.sqlite3')
mount_web(app,Path(os.environ['NEWSRS_PROBE_WEB_DIR']))
try:
 with TestClient(app, client=('127.0.0.1',12345)) as client:
  def check(response, expected=200):
   if response.status_code!=expected: raise RuntimeError('Unexpected API status '+str(response.status_code))
   return response.json()
  page=client.get('/')
  scripts=re.findall(r'<script[^>]+src="(/assets/[^\"]+\.js)"',page.text)
  if page.status_code!=200 or len(scripts)!=1:raise RuntimeError('Packaged web UI unavailable')
  script=client.get(scripts[0])
  if script.status_code!=200 or b'flatpak_runtime' not in script.content:raise RuntimeError('New UI choice missing')
  feed=check(client.post('/api/v1/feeds',json={'title':'Fiktivní zdroj','url':'https://example.org/rss'}),201)
  xml=b'<rss><channel><item><guid>synthetic</guid><title>Fiktivni zprava</title></item></channel></rss>'
  with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200,xml,None,None,url)):
   check(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
  article=check(client.get('/api/v1/articles'))[0]
  check(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
  lyric=check(client.post('/api/v1/lyrics',json={'article_id':article['id'],
     'article_revision_id':article['current_revision_id'],'title':'Fiktivní text','body':'Testovací text.'}),201)
  lyric=check(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
  queue=JobQueue(engine)
  job,_=queue.enqueue('packaged-hls-fixture',JobSpec(lyric['current']['id'],'yue2','synthetic',10,42))
  lease=queue.claim()
  directory=root/'music-artifacts';directory.mkdir(mode=0o700,exist_ok=True)
  artifact=directory/(job.id+'.wav')
  with wave.open(str(artifact),'wb') as out:
   out.setparams((2,2,48000,0,'NONE','not compressed'))
   pcm=b''.join(struct.pack('<hh',int(8192*math.sin(2*math.pi*440*i/48000)),
       int(8192*math.sin(2*math.pi*660*i/48000))) for i in range(48000))
   out.writeframes(pcm*6)
  artifact.chmod(0o600);raw=artifact.read_bytes()
  queue.finish_artifact(job.id,lease.token,hashlib.sha256(raw).hexdigest(),
     {'bytes':len(raw),'frames':288000,'sample_rate':48000,'channels':2,'sample_width':2})
  check(client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}),201)
  playlist=check(client.post('/api/v1/playlist/entries',json={'artifact_id':job.id,'expected_revision':0}),201)
  if playlist['entries'][0]['artifact_id']!=job.id: raise RuntimeError('Wrong playlist item')
  started=check(client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':'flatpak_runtime'}))
  if started['status']!='running' or manager._ffmpeg_temp is None: raise RuntimeError('Bridge did not start')
  if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'ready','revision':1,'entries':1}:
   raise RuntimeError('Bridge playlist check did not report the approved entry')
  port=started['port']; wrapper=Path(manager._ffmpeg_temp.name)/'ffmpeg';temporary=wrapper.parent
  try:
   with httpx.Client(trust_env=False,timeout=30) as http:
    base=f'http://127.0.0.1:{port}'
    manifest=http.get(base+'/hls/index.m3u8')
    if manifest.status_code!=200: raise RuntimeError('HLS manifest unavailable')
    paths=[line for line in manifest.text.splitlines() if line.startswith('/hls/')]
    if len(paths)!=1:raise RuntimeError('Unexpected playlist')
    segment=http.get(base+paths[0])
    if segment.status_code!=200 or not segment.content or segment.content[0]!=0x47 or len(segment.content)%188:
     raise RuntimeError('HLS transport unavailable')
    decoded=subprocess.run([str(wrapper),'-nostdin','-v','error','-protocol_whitelist','pipe','-f','mpegts',
       '-i','pipe:0','-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],input=segment.content,
       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=30).stdout
    if len(decoded)<48000*4 or len(decoded)%4 or not any(decoded):raise RuntimeError('Decoded audio invalid')
    with http.stream('GET',base+'/live/audio.ts') as live:
     if live.status_code!=200 or live.headers.get('content-type')!='video/mp2t':raise RuntimeError('Live stream unavailable')
     live_data=bytearray()
     for chunk in live.iter_bytes(chunk_size=8192):
      live_data.extend(chunk)
      if len(live_data)>=49152:break
     reported=check(client.get('/api/v1/playback/lease/current'))['reported']
     if not reported or reported['entry_id']!=playlist['entries'][0]['id']:
      raise RuntimeError('Packaged live stream did not report its current entry')
     if client.post('/api/v1/playback/lease/acquire').status_code!=409:
      raise RuntimeError('Browser playback was not excluded during the live stream')
    for _ in range(80):
     available=client.post('/api/v1/playback/lease/acquire')
     if available.status_code==200:break
     if available.status_code!=409:raise RuntimeError('Unexpected lease status after disconnect')
     time.sleep(.1)
    else:raise RuntimeError('Live stream did not release the playback lease')
    check(client.post('/api/v1/playback/lease/release',json={'token':available.json()['token']}))
    if check(client.get('/api/v1/playback/lease/current'))['reported'] is not None:
     raise RuntimeError('Current entry was not cleared')
    live_decoded=subprocess.run([str(wrapper),'-nostdin','-v','error','-protocol_whitelist','pipe','-f','mpegts',
       '-i','pipe:0','-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],input=bytes(live_data),
       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=30).stdout
    if len(live_decoded)<48000*4 or len(live_decoded)%4 or not any(live_decoded):raise RuntimeError('Live audio decode invalid')
    samples=struct.unpack('<'+str(len(live_decoded)//2)+'h',live_decoded)
    def power(channel,frequency):
     values=samples[channel::2]; n=min(len(values),48000)
     return abs(sum(values[i]*complex(math.cos(2*math.pi*frequency*i/48000),-math.sin(2*math.pi*frequency*i/48000)) for i in range(n)))
    if power(0,440)<3*max(1,power(0,660)) or power(1,660)<3*max(1,power(1,440)):
     raise RuntimeError('Live stereo channels did not contain expected tones')
    check(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}))
    if http.get(base+paths[0]).status_code!=409 or http.get(base+'/hls/index.m3u8').status_code!=409:
     raise RuntimeError('Revoked source still available')
    if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'not_ready'}:
     raise RuntimeError('Bridge playlist check did not reflect revocation')
   segment_digest=hashlib.sha256(segment.content).hexdigest()
  finally:
   if check(client.post('/api/v1/obs/hls-bridge/stop'))['status']!='stopped':raise RuntimeError('Bridge did not stop')
  if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'stopped'}:
   raise RuntimeError('Stopped bridge was not reported')
  if temporary.exists():raise RuntimeError('Temporary launcher was not removed')
  try:
   with socket.create_connection(('127.0.0.1',port),timeout=.5): raise RuntimeError('Bridge listener still reachable')
  except (ConnectionRefusedError,TimeoutError):pass
  print(json.dumps({'ok':True,'packaged_web_ui_served':True,'new_ffmpeg_choice_in_bundle':True,
    'synthetic_audio':True,'flatpak_runtime_ffmpeg':True,'manifest_ok':True,
    'segment_sha256':segment_digest,'segment_bytes':len(segment.content),'decoded_stereo_frames':len(decoded)//4,
    'live_mpegts_decoded_stereo_frames':len(live_decoded)//4,'live_stereo_tones_verified':True,
    'live_current_entry_reported':True,'concurrent_browser_playback_blocked':True,
    'live_disconnect_released_lease_and_cleared_report':True,
    'source_revocation_blocks_new_requests':True,'playlist_check_ready_and_revoked':True,
    'playlist_check_stopped':True,'temporary_launcher_removed':True,'listener_closed':True}))
finally:
 manager.close();engine.dispose()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local', action='store_true')
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to start the disposable local HLS service.')
    package = args.package.resolve(strict=True)
    if not re.fullmatch('[0-9a-f]{64}', args.expected_sha256) or hashlib.sha256(package.read_bytes()).hexdigest() != args.expected_sha256:
        parser.error('Package hash does not match the expected value.')
    with tempfile.TemporaryDirectory(prefix='newsrs-deb-hls-') as directory:
        root=Path(directory); unpacked=root/'package';home=root/'home';data=root/'data'
        unpacked.mkdir();home.mkdir(mode=0o700);data.mkdir(mode=0o700)
        subprocess.run(['dpkg-deb','--extract',str(package),str(unpacked)],stdin=subprocess.DEVNULL,check=True)
        env={'HOME':str(home),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','NEWSRS_DATA_DIR':str(data),
             'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(unpacked/'usr/lib/newsrs-prototype/python'),
             'NEWSRS_PROBE_WEB_DIR':str(unpacked/'usr/share/newsrs-prototype/web')}
        subprocess.run([str(unpacked/'usr/bin/newsrs-prototype'),'init'],env=env,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,check=True)
        subprocess.run(['/usr/bin/python3.14','-s','-c',RUNNER],env=env,stdin=subprocess.DEVNULL,check=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
