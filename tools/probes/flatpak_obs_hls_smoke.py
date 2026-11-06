#!/usr/bin/env python3
"""Opt-in synthetic HLS recording between packaged NewsRS and isolated OBS.

Creates a private network namespace with only loopback. OBS uses a disposable
profile, software rendering and a private X server; no user scenes, audio
hardware or external streaming service are used.
"""
import argparse
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import urllib.request
import wave

import flatpak_hls_smoke as hls
import audio_similarity
import ts_timing_observer

ROOT = Path(__file__).resolve().parents[2]

OBS_EXPERIMENT = r'''
import asyncio, json, math, os, struct, subprocess, sys, time
from pathlib import Path
sys.path[:0]=['/work/backend','/work/packages']
from newsrs.obs_status import _dictionary,_receive,_send,_token
from websockets.asyncio.client import connect
config=json.loads(sys.stdin.readline())
port=int(os.environ['NEWSRS_TEST_HLS_PORT'])
if not 1<=port<=65535:raise RuntimeError('invalid test port')
async def run():
 async with connect(f"ws://127.0.0.1:{config['port']}",proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify failed')
  async def call(kind,data=None):
   allowed=('GetStreamStatus','GetRecordStatus','CreateScene','SetCurrentProgramScene','CreateInput','RemoveInput','SetSceneItemEnabled','SetVideoSettings','SetProfileParameter','SetRecordDirectory','GetRecordDirectory','StartRecord','StopRecord')
   if kind not in allowed:raise RuntimeError('request prohibited')
   request={'requestType':kind,'requestId':kind}
   if data is not None:request['requestData']=data
   await _send(ws,{'op':6,'d':request});reply=await _receive(ws);body=_dictionary(reply.get('d'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or _dictionary(body.get('requestStatus')).get('result') is not True:raise RuntimeError('request rejected: '+kind)
   return _dictionary(body.get('responseData',{}))
  if (await call('GetStreamStatus'))['outputActive'] or (await call('GetRecordStatus'))['outputActive']:raise RuntimeError('unexpected output')
  scene='NewsRS synthetic HLS';await call('CreateScene',{'sceneName':scene});await call('SetCurrentProgramScene',{'sceneName':scene})
  await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
  for section,name,value in [('Output','Mode','Simple'),('SimpleOutput','RecQuality','Small'),('SimpleOutput','RecEncoder','x264'),('SimpleOutput','RecFormat2','mkv')]:
   await call('SetProfileParameter',{'parameterCategory':section,'parameterName':name,'parameterValue':value})
  output=Path('/work/home/synthetic-recordings');output.mkdir(mode=0o700,exist_ok=True)
  await call('SetRecordDirectory',{'recordDirectory':str(output)})
  if (await call('GetRecordDirectory')).get('recordDirectory')!=str(output):raise RuntimeError('record directory mismatch')
  source=await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic HLS','inputKind':'ffmpeg_source',
   'inputSettings':{'is_local_file':False,'input':f'http://127.0.0.1:{port}/hls/index.m3u8','input_format':'hls','restart_on_activate':True,'close_when_inactive':True},'sceneItemEnabled':False})
  recorded=None
  try:
   if (await call('GetStreamStatus'))['outputActive']:raise RuntimeError('stream active')
   await call('StartRecord');await asyncio.sleep(1)
   if not (await call('GetRecordStatus'))['outputActive']:raise RuntimeError('recording did not start')
   recording_start_monotonic=time.monotonic()
   await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':True})
   await asyncio.sleep(8)
   await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':False})
  finally:
   if (await call('GetRecordStatus'))['outputActive']:
    recording_end_monotonic=time.monotonic()
    recorded=await call('StopRecord')
  if not recorded or (await call('GetStreamStatus'))['outputActive']:raise RuntimeError('unexpected recording or stream state')
  for _ in range(60):
   if not (await call('GetRecordStatus'))['outputActive']:break
   await asyncio.sleep(.2)
  else:raise RuntimeError('recording did not finish stopping')
  await call('RemoveInput',{'inputName':'Synthetic HLS'})
  path=Path(recorded['outputPath']).resolve(strict=True)
  if path.parent!=output.resolve() or not path.is_file() or path.stat().st_size>100*1024*1024:raise RuntimeError('unsafe recording')
  pcm=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
  if len(pcm)%4 or len(pcm)<48000*4:raise RuntimeError('invalid audio')
  values=struct.unpack('<'+str(len(pcm)//2)+'h',pcm)
  windows=[]
  for start in range(0,len(values)//2-24000+1,24000):
   def mag(channel,freq):
    samples=values[2*start+channel:2*(start+24000):2]
    real=sum(v*math.cos(2*math.pi*freq*i/48000) for i,v in enumerate(samples))
    imag=sum(v*math.sin(2*math.pi*freq*i/48000) for i,v in enumerate(samples))
    return math.hypot(real,imag)/len(samples)
   windows.append([round(mag(0,440),2),round(mag(0,660),2),round(mag(1,440),2),round(mag(1,660),2)])
  good=[i for i,(l440,l660,r440,r660) in enumerate(windows) if l440>300 and r660>300 and l440>4*l660 and r660>4*r440]
  if not good:raise RuntimeError('stereo tones missing from recording')
  return {'ok':True,'audio_test_ok':True,'recording_stopped':True,'recording_inactive_confirmed':True,'stream_inactive':True,'time_namespace':os.stat('/proc/self/ns/time').st_ino,'recording_start_monotonic':recording_start_monotonic,'recording_end_monotonic':recording_end_monotonic,'decoded_frames':len(values)//2,'matching_stereo_windows':good,'frequency_windows':windows}
print(json.dumps(asyncio.run(asyncio.wait_for(run(),timeout=35))))
'''

OBS_CHILD = r'''
import os,sys
sys.path.insert(0,sys.argv[1])
import obs_runtime_isolation as probe
port=sys.argv[2];network=sys.argv[3];soak=int(sys.argv[4]);program=sys.argv[5]
if program!='__default__':probe.NEWSRS_EXPERIMENT=program
probe.CHECK=probe.CHECK.replace("print(json.dumps(result,sort_keys=True))","result['private_network_verified']=str(os.stat('/proc/self/ns/net').st_ino)==os.environ.get('NEWSRS_TEST_NET_INODE')\nprint(json.dumps(result,sort_keys=True))")
window_helper=probe.NEWSRS_EXPERIMENT[probe.NEWSRS_EXPERIMENT.index('def private_window_titles():'):probe.NEWSRS_EXPERIMENT.index('def png_chunk(')] if program=='__default__' else None
# Read only the isolated X server and our own OBS process when graceful shutdown times out.
if window_helper is None:
 import obs_runtime_isolation as original_probe
 # OBS_EXPERIMENT is replaced above; obtain the unchanged helper from the source file.
 source=open(original_probe.__file__,encoding='utf-8').read()
 start=source.index('def private_window_titles():');end=source.index('def png_chunk(',start)
 window_helper=source[start:end]
probe.SMOKE=probe.SMOKE.replace('import signal, subprocess, secrets, time\n','import signal, subprocess, secrets, time\n'+window_helper)
probe.SMOKE=probe.SMOKE.replace('try:process.wait(timeout=4)','try:process.wait(timeout=15)')
if any(marker in program for marker in ('NEWSRS_FULL_TRACK_MARKER','NEWSRS_VISUAL_RECOVERY_MARKER','NEWSRS_PACKAGED_VST_MARKER','NEWSRS_VISUAL_DIAGNOSTIC_MARKER')):
 anchor='else 50,close_fds=True)'
 if anchor not in probe.SMOKE:raise RuntimeError('Unexpected integration timeout guard')
 probe.SMOKE=probe.SMOKE.replace(anchor,'else 90,close_fds=True)',1)
if 'NEWSRS_SOAK_MARKER' in program:
 if not 60<=soak<=300 or soak%10:raise RuntimeError('Invalid soak timeout')
 anchor='else 50,close_fds=True)'
 if anchor not in probe.SMOKE:raise RuntimeError('Unexpected soak integration timeout guard')
 probe.SMOKE=probe.SMOKE.replace(anchor,'else '+str(soak+100)+',close_fds=True)',1)
probe.SMOKE=probe.SMOKE.replace('except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)',"""except subprocess.TimeoutExpired:
    out['shutdown_windows']=private_window_titles()
    threads=[]
    for item in sorted((Path('/proc')/str(process.pid)/'task').iterdir()):
     try:threads.append({'name':(item/'comm').read_text().strip(),'waiting_on':(item/'wchan').read_text().strip()})
     except OSError:pass
    out['shutdown_threads']=threads[:100]
    process.kill();process.wait(timeout=3)""")
probe.EXPECTED=dict(probe.EXPECTED,host_test_listener_reachable=True,private_network_verified=True)
original=probe.subprocess.run
def guarded_run(args,*a,**kw):
 if isinstance(args,list) and args and args[0]=='bwrap' and '--setenv' in args and args[-1].startswith(probe.CHECK):
  args=list(args);args.insert(args.index('--unshare-all')+1,'--share-net')
  index=args.index('/usr/bin/python3')
  args[index:index]=['--setenv','NEWSRS_TEST_HLS_PORT',port,'--setenv','NEWSRS_TEST_NET_INODE',network]
  if 'NEWSRS_SOAK_MARKER' in program:kw['timeout']=soak+130
 return original(args,*a,**kw)
probe.subprocess.run=guarded_run
sys.argv=[probe.__file__,'--obs-vst' if 'NEWSRS_PACKAGED_VST_MARKER' in program else '--obs-audio']
raise SystemExit(probe.main())
'''


def generated_audio_experiment(experiment, reference_pcm, full_track=False):
    """Compare captured OBS audio against an envelope of the generated input."""
    envelope = audio_similarity._envelope(reference_pcm)
    if len(envelope) < 200 or len(envelope) > 1200:
        raise ValueError('Unexpected generated reference duration.')
    comparison = inspect.getsource(audio_similarity.similarity)
    anchor = 'a, b = _envelope(reference), _envelope(captured)'
    if anchor not in comparison:
        raise RuntimeError('Audio comparison fixture changed.')
    comparison = comparison.replace(anchor, 'a, b = reference, _envelope(captured)', 1)
    if full_track:
        if 'minimum = 80' not in comparison:raise RuntimeError('Audio overlap guard changed.')
        # Require the whole reference, except at most two 50 ms boundary windows.
        comparison = comparison.replace('minimum = 80', f'minimum = {max(80, len(envelope) - 2)}', 1)
    code = ('  from array import array\n' +
            textwrap.indent(inspect.getsource(audio_similarity._envelope), '  ') +
            textwrap.indent(comparison, '  ') +
            '  reference_envelope=' + repr([round(value, 3) for value in envelope]) + '\n' +
            "  captured=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:a:0','-ac','1','-ar','8000','-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout\n" +
            "  comparison=similarity(reference_envelope,captured)\n" +
            "  if comparison.get('matched') is not True:raise RuntimeError('Generated audio did not match OBS recording')\n" +
            "  import random\n  rng=random.Random(72831)\n" +
            "  unrelated=similarity([rng.uniform(200,10000) for _ in reference_envelope],captured)\n" +
            "  if unrelated.get('matched') is not False:raise RuntimeError('Unrelated reference falsely matched')\n")
    start = experiment.index('  windows=[]')
    end = experiment.index("  return {'ok':True", start)
    result = experiment[:start] + code + experiment[end:]
    result = result.replace("  values=struct.unpack('<'+str(len(pcm)//2)+'h',pcm)", '  decoded_frames=len(pcm)//4', 1)
    result = result.replace("'decoded_frames':len(values)//2", "'decoded_frames':decoded_frames", 1)
    old = "'matching_stereo_windows':good,'frequency_windows':windows"
    if old not in result:
        raise RuntimeError('OBS result fixture changed.')
    return result.replace(old, "'generated_audio_similarity':comparison,'unrelated_control_similarity':unrelated", 1)


def visual_overlay_overlap(reference, recorded):
    """Compare non-red overlay pixels in a source and recorded 64×36 frame."""
    if len(reference) != 64 * 36 * 4 or len(recorded) != 64 * 36 * 4:
        raise ValueError('Invalid visual comparison frame')
    source = {i // 4 for i in range(0, len(reference), 4)
              if not (reference[i] > 200 and reference[i+1] < 70 and reference[i+2] < 70 and reference[i+3] > 200)}
    output = {i // 4 for i in range(0, len(recorded), 4)
              if not (recorded[i] > 180 and recorded[i+1] < 90 and recorded[i+2] < 90 and recorded[i+3] > 200)}
    overlap = len(source & output)
    return {'source_pixels': len(source), 'recorded_pixels': len(output), 'overlap_pixels': overlap,
            'matched': len(source) >= 10 and overlap >= max(10, len(source) // 4)}


def add_recorded_visual_check(experiment):
    """Require fixture pixels and the overlay shape in decoded video frames."""
    audio_decode_anchor = "  pcm=subprocess.run("
    recorded_video = textwrap.indent(inspect.getsource(visual_overlay_overlap), '  ') + """  def recorded_frame_at(seconds):
   frame=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-ss',str(seconds),'-i',str(path),'-map','0:v:0',
    '-frames:v','1','-vf','scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],
    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
   if len(frame)!=64*36*4:raise RuntimeError('Recorded video frame missing')
   return frame
  def recorded_red(frame):
   return sum(1 for i in range(0,len(frame),4) if frame[i]>180 and frame[i+1]<90 and frame[i+2]<90 and frame[i+3]>200)
  frame_3s=recorded_frame_at(3);frame_8s=recorded_frame_at(8)
  recorded_red_3s=recorded_red(frame_3s);recorded_red_8s=recorded_red(frame_8s)
  if min(recorded_red_3s,recorded_red_8s)<1900:raise RuntimeError('Expected image absent from recorded video')
  recorded_overlay=visual_overlay_overlap(rgba,frame_8s)
  if not recorded_overlay['matched']:raise RuntimeError('Expected overlay shape absent from recorded video')
"""
    if audio_decode_anchor not in experiment or "'visual_red_pixels':visual_red," not in experiment:
        raise RuntimeError('Recorded visual fixture mismatch.')
    return experiment.replace(audio_decode_anchor,recorded_video+audio_decode_anchor,1).replace(
        "'visual_red_pixels':visual_red,", "'recorded_red_3s':recorded_red_3s,'recorded_red_8s':recorded_red_8s,'recorded_overlay':recorded_overlay,'visual_red_pixels':visual_red,",1)


def classify_slideshow_frame(frame):
    """Classify the central area of a decoded synthetic red/video/blue frame."""
    if len(frame) != 64 * 36 * 4:
        raise ValueError('Invalid slideshow frame')
    counts = dict.fromkeys(('R', 'G', 'Y', 'B'), 0)
    for y in range(5, 26):
        for x in range(8, 56):
            p = (y * 64 + x) * 4
            r, g, b = frame[p:p + 3]
            if r > 150 and g < 100 and b < 100: counts['R'] += 1
            elif g > 150 and r < 100 and b < 100: counts['G'] += 1
            elif r > 150 and g > 150 and b < 100: counts['Y'] += 1
            elif b > 150 and r < 100 and g < 100: counts['B'] += 1
    color = max(counts, key=counts.get)
    return color if counts[color] >= 700 else '?'


def slideshow_sequence(frames):
    """Require both video colors and the declared cyclic media order."""
    colors = [classify_slideshow_frame(frame) for frame in frames]
    phases = []
    for color in colors:
        phase = 'V' if color in ('G', 'Y') else color
        if phase != '?' and (not phases or phases[-1] != phase): phases.append(phase)
    order = ''.join(phases)
    successor = {'R': 'V', 'V': 'B', 'B': 'R'}
    matched = ('G' in colors and 'Y' in colors and len(phases) >= 3
               and all(successor.get(first) == second for first, second in zip(phases, phases[1:])))
    return {'matched': matched, 'sampled_colors': ''.join(colors), 'media_order': order}


def add_slideshow_recording_check(experiment):
    anchor = "  pcm=subprocess.run("
    result_anchor = "'visual_red_pixels':visual_red,"
    if anchor not in experiment or result_anchor not in experiment:
        raise RuntimeError('Slideshow recording fixture mismatch.')
    code = textwrap.indent(inspect.getsource(classify_slideshow_frame), '  ')
    code += textwrap.indent(inspect.getsource(slideshow_sequence), '  ')
    code += """  video=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:v:0',
   '-vf','fps=2,scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],
   stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
  frame_size=64*36*4
  if len(video)%frame_size or len(video)<frame_size*20:raise RuntimeError('Slideshow recording incomplete')
  slideshow=slideshow_sequence([video[i:i+frame_size] for i in range(0,len(video),frame_size)])
  if not slideshow['matched']:raise RuntimeError('Expected slideshow and animated video missing from recording')
"""
    return experiment.replace(anchor,code+anchor,1).replace(result_anchor,"'slideshow':slideshow,"+result_anchor,1)


def add_video_stability_recording_check(experiment):
    anchor = "  pcm=subprocess.run("
    result_anchor = "'visual_red_pixels':visual_red,"
    if anchor not in experiment or result_anchor not in experiment:
        raise RuntimeError('Video stability recording fixture mismatch.')
    code = textwrap.indent(inspect.getsource(classify_slideshow_frame), '  ')
    code += """  video=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:v:0',
   '-vf','fps=2,scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],
   stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,check=True).stdout
  frame_size=64*36*4
  if len(video)%frame_size or len(video)<frame_size*40:raise RuntimeError('Video stability recording incomplete')
  colors=[classify_slideshow_frame(video[i:i+frame_size]) for i in range(0,len(video),frame_size)]
  late=colors[34:]
  if len(late)<8 or late.count('G')<2 or late.count('Y')<2 or sum(c in ('G','Y') for c in late)<len(late)*.8:
   raise RuntimeError('Video stopped advancing or showed a fallback after 17 seconds')
  stability={'sampled_colors':''.join(colors),'late_green':late.count('G'),'late_yellow':late.count('Y'),'late_total':len(late)}
"""
    return experiment.replace(anchor,code+anchor,1).replace(result_anchor,"'video_stability':stability,"+result_anchor,1)


def add_visual_recovery_recording_check(experiment):
    anchor = "  pcm=subprocess.run("
    result_anchor = "'visual_red_pixels':visual_red,"
    if anchor not in experiment or result_anchor not in experiment:
        raise RuntimeError('Visual recovery recording fixture mismatch.')
    code = """  def red_at(seconds):
   frame=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-ss',str(seconds),'-i',str(path),'-map','0:v:0',
    '-frames:v','1','-vf','scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],
    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
   if len(frame)!=64*36*4:raise RuntimeError('Recovery recording frame missing')
   return sum(1 for i in range(0,len(frame),4) if frame[i]>180 and frame[i+1]<90 and frame[i+2]<90 and frame[i+3]>200)
  red_before=red_at(3);red_after=red_at(32)
  if red_before>100 or red_after<1900:raise RuntimeError('Expected recovery was absent from recording: before='+str(red_before)+', after='+str(red_after))
"""
    return experiment.replace(anchor,code+anchor,1).replace(result_anchor,"'recorded_red_before':red_before,'recorded_red_after':red_after,"+result_anchor,1)


def vst_window_effect(windows):
    """Compare settled dry/wet/dry stereo tone amplitudes in the recording."""
    if len(windows) < 40 or any(len(row) != 4 for row in windows):
        return {'matched': False}
    groups = (range(6, 12), range(20, 26), range(34, 40))
    def median(values):
        ordered = sorted(values)
        return (ordered[2]+ordered[3])/2
    means = [[median([windows[i][channel] for i in group]) for channel in range(4)] for group in groups]
    low_windows = [[i for i in group if windows[i][0] < row[0]*.75 or windows[i][3] < row[3]*.75]
                   for group, row in zip(groups, means)]
    matched = all(before > 300 and after > 300 and abs(before-after) < before*.20
                  and abs(before-wet) > before*.10
                  for before, wet, after in ((means[0][0], means[1][0], means[2][0]),
                                               (means[0][3], means[1][3], means[2][3])))
    clean = all(row[0] > 4 * row[1] and row[3] > 4 * row[2] for row in means) and all(len(low)<=2 for low in low_windows)
    stable = clean and all(means[0][channel]>300 and all(abs(row[channel]-means[0][channel])<means[0][channel]*.20 for row in means[1:]) for channel in (0,3))
    matched = matched and clean
    return {'matched': matched, 'median_magnitudes': [[round(value, 2) for value in row] for row in means],
            'low_level_windows': low_windows, 'stable_without_effect': stable}


def add_vst_recording_check(experiment, negative_control=False):
    anchor="  if not good:raise RuntimeError('stereo tones missing from recording')"
    result_anchor="'matching_stereo_windows':good,"
    if anchor not in experiment or result_anchor not in experiment:
        raise RuntimeError('VST recording fixture mismatch.')
    code=textwrap.indent(inspect.getsource(vst_window_effect),'  ')+"""  vst_effect=vst_window_effect(windows)
  if not vst_effect['matched']:raise RuntimeError('VST dry/wet/dry recording did not match')
  maps=Path('/proc/'+str(config['obs_pid'])+'/maps').read_text(errors='replace')
  vst_mapped=all('/work/vst/'+name in maps for name in ('compressor-stereo.so','liblsp-plugins-vst2.so'))
  if not vst_mapped:raise RuntimeError('Expected VST test files were not loaded by OBS')
"""
    if negative_control:
        code=code.replace("if not vst_effect['matched']:raise RuntimeError('VST dry/wet/dry recording did not match')",
                          "if vst_effect['matched'] or not vst_effect.get('stable_without_effect'):raise RuntimeError('Disabled VST control was not stable')",1)
    return experiment.replace(anchor,anchor+'\n'+code,1).replace(result_anchor,"'vst_effect':vst_effect,'vst_mapped':vst_mapped,"+result_anchor,1)


def tone_continuity(samples):
    """Summarize synthetic stereo tone energy and phase in 50 ms windows."""
    import math
    if len(samples)%2 or len(samples)<48000*2*8:
        raise ValueError('Synthetic tone recording too short')
    size=2400
    first=4*48000//size
    last=min(20*48000//size,(len(samples)//2-2*48000)//size)
    if last-first<100:raise ValueError('Synthetic tone interval too short')
    result={}
    for channel,frequency in ((0,440),(1,660)):
        sine=[math.sin(2*math.pi*frequency*i/48000) for i in range(size)]
        cosine=[math.cos(2*math.pi*frequency*i/48000) for i in range(size)]
        windows=[]
        for index in range(first,last):
            values=samples[index*size*2+channel:(index+1)*size*2:2]
            rms=math.sqrt(sum(value*value for value in values)/size)
            real=sum(value*cosine[i] for i,value in enumerate(values))/size
            imag=sum(value*sine[i] for i,value in enumerate(values))/size
            windows.append((index,rms,math.hypot(real,imag),math.atan2(imag,real)))
        def median(values):
            ordered=sorted(values);n=len(ordered)
            return (ordered[(n-1)//2]+ordered[n//2])/2
        rms_ref=median([row[1] for row in windows]);tone_ref=median([row[2] for row in windows])
        if rms_ref<500 or tone_ref<300:raise ValueError('Synthetic tone baseline absent')
        low_rms=[{'seconds':round(index*.05,2),'ratio':round(rms/rms_ref,3)} for index,rms,_,_ in windows if rms<rms_ref*.5]
        low_tone=[{'seconds':round(index*.05,2),'ratio':round(magnitude/tone_ref,3)} for index,_,magnitude,_ in windows if magnitude<tone_ref*.5]
        jumps=[]
        for previous,current in zip(windows,windows[1:]):
            if min(previous[2],current[2])<tone_ref*.5:continue
            delta=math.atan2(math.sin(current[3]-previous[3]),math.cos(current[3]-previous[3]))
            if abs(delta)>.4:jumps.append({'seconds':round(current[0]*.05,2),'degrees':round(math.degrees(delta),1)})
        result['left' if channel==0 else 'right']={'rms_baseline':round(rms_ref,2),'tone_baseline':round(tone_ref,2),
          'minimum_rms_ratio':round(min(row[1] for row in windows)/rms_ref,3),
          'minimum_tone_ratio':round(min(row[2] for row in windows)/tone_ref,3),
          'low_rms_windows':low_rms,'low_tone_windows':low_tone,'phase_changes':jumps}
    return {'window_seconds':.05,'from_seconds':round(first*.05,2),'until_seconds':round(last*.05,2),'channels':result}


def add_tone_diagnostic(experiment, long_tone=False):
    anchor="  recorded=None"
    result_anchor="'matching_stereo_windows':good,"
    if anchor not in experiment or result_anchor not in experiment:
        raise RuntimeError('Tone diagnostic fixture mismatch.')
    code="""  import time
  direct_start=time.monotonic()
  direct_pcm=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-probesize','32768','-analyzeduration','0',
   '-i',f'http://127.0.0.1:{port}/live/audio.ts','-t','22','-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],
   stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45,check=True).stdout
  direct_elapsed=time.monotonic()-direct_start
  if len(direct_pcm)%4 or not 48000*4*20<=len(direct_pcm)<=48000*4*24:raise RuntimeError('Direct tone capture incomplete')
  import urllib.request
  for _ in range(100):
   with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=3) as response: direct_status=json.loads(response.read())
   if direct_status.get('phase')=='idle':break
   await asyncio.sleep(.1)
  else:raise RuntimeError('Direct tone listener did not disconnect')
"""
    if long_tone:
        marker="  if len(direct_pcm)%4 or not 48000*4*20<=len(direct_pcm)<=48000*4*24:raise RuntimeError('Direct tone capture incomplete')"
        code=code.replace(marker,marker+"\n  if direct_elapsed>=29:raise RuntimeError('Long tone capture could have crossed a repeat boundary')",1)
    analyzer=textwrap.indent(inspect.getsource(tone_continuity),'  ')+"""  direct_values=struct.unpack('<'+str(len(direct_pcm)//2)+'h',direct_pcm)
  direct_tone=tone_continuity(direct_values)
  obs_tone=tone_continuity(values)
"""
    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
    if check not in experiment:raise RuntimeError('Tone diagnostic audio fixture mismatch.')
    return experiment.replace(anchor,code+anchor,1).replace(check,check+'\n'+analyzer,1).replace(
        result_anchor,"'direct_elapsed_seconds':round(direct_elapsed,3),'direct_tone':direct_tone,'obs_tone':obs_tone,"+result_anchor,1)


def add_transport_diagnostic(experiment):
    start="   await call('StartRecord');await asyncio.sleep(1)"
    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
    output="'matching_stereo_windows':good,"
    if start not in experiment or check not in experiment or output not in experiment:
        raise RuntimeError('Transport diagnostic fixture mismatch.')
    timed="""   import time
   record_request_ns=time.monotonic_ns()
   await call('StartRecord')
   record_confirmed_ns=time.monotonic_ns()
   record_time_namespace=os.readlink('/proc/self/ns/time')
   await asyncio.sleep(1)"""
    analyze=textwrap.indent(inspect.getsource(tone_continuity),'  ')+"  obs_tone=tone_continuity(values)\n"
    return experiment.replace(start,timed,1).replace(check,check+'\n'+analyze,1).replace(
        output,"'record_request_ns':record_request_ns,'record_confirmed_ns':record_confirmed_ns,'record_time_namespace':record_time_namespace,'obs_tone':obs_tone,"+output,1)


def summarize_soak(windows, seconds):
    """Summarize half-second tone windows, excluding startup and recording tail."""
    if type(seconds) is not int or not 60 <= seconds <= 300 or len(windows) < 2 * (seconds - 3):
        raise ValueError('Incomplete soak recording')
    first, last = 12, min(len(windows) - 4, 2 * seconds)
    if last <= first:
        raise ValueError('Missing measured interval')
    bad = []
    for index in range(first, last):
        item = windows[index]
        if len(item) != 4:
            raise ValueError('Invalid tone window')
        l440, l660, r440, r660 = item
        if not (l440 > 300 and r660 > 300 and l440 > 4*l660 and r660 > 4*r440):
            bad.append(index)
    longest = run = 0
    previous = -2
    for index in bad:
        run = run + 1 if index == previous + 1 else 1
        longest = max(longest, run); previous = index
    count = last - first
    return {'from_seconds':first / 2, 'until_seconds':last / 2, 'window_seconds':.5,
            'tested_windows':count, 'mismatched_windows':len(bad),
            'longest_mismatched_run_seconds':longest / 2,
            'mismatched_window_seconds':[i / 2 for i in bad],
            'within_test_threshold':len(bad) <= max(1, int(count * .05)) and longest <= 2}


def add_soak_recording(experiment, seconds, visual_port=None):
    if type(seconds) is not int or not 60 <= seconds <= 300 or seconds % 10:
        raise ValueError('Invalid soak duration')
    anchor='   await asyncio.sleep(12)'
    check="  if not good or not any(i>=18 for i in good):raise RuntimeError('repeat stereo tones missing from recording')"
    output="'matching_stereo_windows':good,"
    if anchor not in experiment or check not in experiment or output not in experiment or 'run(),timeout=35' not in experiment:
        raise RuntimeError('Soak test fixture mismatch')
    monitor="""   samples=[]
   for step in range(STEPS):
    await asyncio.sleep(10)
    record=await call('GetRecordStatus')
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: state=json.loads(response.read())
    if not record.get('outputActive') or state.get('phase') not in ('sending','starting') or state.get('skipped')!=0:
     raise RuntimeError('Recording or live playback failed during soak')
    samples.append({'seconds':(step+1)*10,'record_duration_ms':record.get('outputDuration'),
                    'record_bytes':record.get('outputBytes'),'phase':state.get('phase'),'skipped':state.get('skipped')})
   if any(type(x['record_duration_ms']) is not int or type(x['record_bytes']) is not int or x['record_bytes']<=0 for x in samples):
    raise RuntimeError('OBS recording progress unavailable')
   if any(b['record_duration_ms']<=a['record_duration_ms'] or b['record_bytes']<=a['record_bytes'] for a,b in zip(samples,samples[1:])):
    raise RuntimeError('OBS recording stopped advancing')
""".replace('STEPS',str(seconds//10))
    visual_output = ''
    visual_analysis = ''
    if visual_port is not None:
        if (type(visual_port) is not int or not 1 <= visual_port <= 65535 or
                "'visual_red_pixels':visual_red," not in experiment or '  pcm=subprocess.run(' not in experiment):
            raise ValueError('Invalid visual soak fixture')
        anchor_sample="   if any(type(x['record_duration_ms'])"
        observation="""    with urllib.request.urlopen('http://127.0.0.1:VISUAL_PORT/api/v1/playback/lease/current',timeout=5) as response: report=json.loads(response.read()).get('reported')
    screenshot=await call('GetSourceScreenshot',{'sourceName':'Synthetic visual','imageFormat':'png','imageWidth':64,'imageHeight':36})
    encoded=base64.b64decode(screenshot['imageData'].split(',',1)[1],validate=True)
    pixels=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','image2pipe','-i','pipe:0','-frames:v','1','-f','rawvideo','-pix_fmt','rgba','pipe:1'],input=encoded,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,check=True).stdout
    if len(pixels)!=64*36*4:raise RuntimeError('Visual soak screenshot missing')
    red=sum(1 for i in range(0,len(pixels),4) if pixels[i]>200 and pixels[i+1]<70 and pixels[i+2]<70 and pixels[i+3]>200)
    age=round(time.time()-report['reported_at'],2) if report else None
    samples[-1].update({'visual_red_pixels':red,'title_reported':bool(report and report.get('title')),'report_age_seconds':age})
    if not report or not report.get('title') or age is None or not -1<=age<9 or red<1900 or red>=visual_red-10:raise RuntimeError('Visual title missing during soak')
""".replace('VISUAL_PORT',str(visual_port))
        monitor=monitor.replace(anchor_sample,observation+anchor_sample,1)
        points=sorted(set([6,*range(60,seconds,60),seconds-1]))
        visual_analysis=f"""  recorded_visual=[]
  for point in {points!r}:
   frame=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-ss',str(point),'-i',str(path),'-map','0:v:0','-frames:v','1','-vf','scale=64:36','-f','rawvideo','-pix_fmt','rgba','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
   if len(frame)!=64*36*4:raise RuntimeError('Recorded visual soak frame missing')
   red=sum(1 for i in range(0,len(frame),4) if frame[i]>180 and frame[i+1]<90 and frame[i+2]<90 and frame[i+3]>200)
   if red<1900 or red>=2294:raise RuntimeError('Visual scene or title missing in recorded frame')
   recorded_visual.append({{'seconds':point,'red_pixels':red}})
"""
        visual_output="'recorded_visual':recorded_visual,"
    analyze=textwrap.indent(inspect.getsource(summarize_soak),'  ')+f"  soak=summarize_soak(windows,{seconds})\n"
    return ('NEWSRS_SOAK_MARKER=True\n'+experiment.replace(anchor,monitor,1).replace(check,check+'\n'+analyze,1)
            .replace('  pcm=subprocess.run(',visual_analysis+'  pcm=subprocess.run(',1)
            .replace(output,visual_output+"'soak':soak,'soak_samples':samples,"+output,1)
            .replace('run(),timeout=35',f'run(),timeout={seconds+70}',1))


def add_visual_diagnostic(experiment, visual_port):
    """Observe title pixels and the reported track throughout repeated playback."""
    if type(visual_port) is not int or not 1 <= visual_port <= 65535:
        raise ValueError('Invalid visual port')
    anchor = '   await asyncio.sleep(12)'
    output = "'visual_red_pixels':visual_red,"
    if anchor not in experiment or output not in experiment or 'run(),timeout=35' not in experiment:
        raise RuntimeError('Visual diagnostic fixture mismatch')
    samples = """   visual_samples=[]
   started=time.monotonic()
   for _ in range(18):
    await asyncio.sleep(2)
    with urllib.request.urlopen('http://127.0.0.1:VISUAL_PORT/api/v1/playback/lease/current',timeout=5) as response: report=json.loads(response.read()).get('reported')
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: status=json.loads(response.read())
    screenshot=await call('GetSourceScreenshot',{'sourceName':'Synthetic visual','imageFormat':'png','imageWidth':64,'imageHeight':36})
    encoded=base64.b64decode(screenshot['imageData'].split(',',1)[1],validate=True)
    pixels=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','image2pipe','-i','pipe:0','-frames:v','1','-f','rawvideo','-pix_fmt','rgba','pipe:1'],input=encoded,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,check=True).stdout
    if len(pixels)!=64*36*4:raise RuntimeError('Visual diagnostic frame missing')
    red=sum(1 for i in range(0,len(pixels),4) if pixels[i]>200 and pixels[i+1]<70 and pixels[i+2]<70 and pixels[i+3]>200)
    visual_samples.append({'elapsed_seconds':round(time.monotonic()-started,2),'red_pixels':red,
     'reported':bool(report and report.get('title')),'report_age_seconds':round(time.time()-report['reported_at'],2) if report else None,
     'phase':status.get('phase'),'skipped':status.get('skipped')})
""".replace('VISUAL_PORT', str(visual_port))
    return ('NEWSRS_VISUAL_DIAGNOSTIC_MARKER=True\n'+experiment.replace(anchor, samples, 1).replace(output, "'visual_samples':visual_samples,"+output, 1)
            .replace('run(),timeout=35','run(),timeout=100',1))


def decode_reference(path):
    """Downsample stereo 48 kHz PCM to 8 kHz mono for an envelope comparison."""
    from array import array
    with wave.open(str(path), 'rb') as audio:
        frames = audio.getnframes()
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (2, 2, 48000) or not 480000 <= frames <= 2880000:
            raise ValueError('Unexpected generated reference format.')
        raw = audio.readframes(frames)
    if len(raw) != frames * 4:
        raise ValueError('Incomplete generated reference.')
    samples = array('h'); samples.frombytes(raw)
    if sys.byteorder != 'little': samples.byteswap()
    downsampled = array('h', (sum(samples[index:index + 12]) // 12 for index in range(0, len(samples) - 11, 12)))
    if sys.byteorder != 'little': downsampled.byteswap()
    return downsampled.tobytes()


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--shared-test-parent', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--synthetic-acestep-root', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--record-new-generated', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--run-synthetic-recording', action='store_true')
    parser.add_argument('--control-audio', action='store_true', help='Record the independent synthetic control source in the same private network.')
    parser.add_argument('--live-audio', action='store_true', help='Record the packaged continuous audio stream instead of the HLS snapshot.')
    parser.add_argument('--repeat', action='store_true', help='Enable repeat and check audio again after the initial track ends.')
    parser.add_argument('--soak-seconds', type=int, help='Measure repeated synthetic live audio for 60–300 seconds (multiples of 10).')
    parser.add_argument('--skip', action='store_true', help='Reject one synthetic track and record a different following track.')
    parser.add_argument('--restore-skipped', action='store_true', help='Reapprove the skipped track after the following track finishes and record its return.')
    parser.add_argument('--manual-skip', action='store_true', help='Request skipping the playing synthetic track and record the next one.')
    parser.add_argument('--revoke-source-during-live', action='store_true', help='Reject the source after synthetic live playback starts.')
    parser.add_argument('--revoke-source-skip', action='store_true', help='After live source revocation, continue with a separately sourced track.')
    parser.add_argument('--revoke-source-control', action='store_true', help='Record the same long synthetic tone without revoking it during recording.')
    parser.add_argument('--manual-skip-after', type=int, default=2, help='Seconds to wait before the synthetic manual skip (2–5).')
    parser.add_argument('--reconnect', action='store_true', help='Reconnect the OBS source during the second synthetic track.')
    parser.add_argument('--edit', action='store_true', help='Reorder and remove upcoming synthetic tracks while recording live audio.')
    parser.add_argument('--visual', action='store_true', help='Also render a packaged synthetic visual scene in OBS.')
    parser.add_argument('--visual-diagnostic', action='store_true', help='Sample synthetic title visibility and playback reports over repeated playback.')
    parser.add_argument('--slideshow', action='store_true', help='Record and check synthetic image/video slideshow in OBS.')
    parser.add_argument('--slideshow-stability', action='store_true', help='Check a looping video remains healthy beyond the stall timeout.')
    parser.add_argument('--overlay-stability', action='store_true', help='Check a healthy full-frame video overlay instead of the slideshow video.')
    parser.add_argument('--visual-recovery', action='store_true', help='Restore an unavailable synthetic image while OBS records.')
    parser.add_argument('--vst2-product', action='store_true', help='Toggle a verified VST2 filter through the packaged application while recording.')
    parser.add_argument('--vst2-control', action='store_true', help='Keep the VST2 filter disabled in all three measurement intervals.')
    parser.add_argument('--vst2-diagnostic', action='store_true', help='Compare direct live audio and OBS recordings with 50 ms tone measurements.')
    parser.add_argument('--tone-long', action='store_true', help='Use a 30-second synthetic tone to avoid track boundaries during capture or source revocation.')
    parser.add_argument('--observe-transport', action='store_true', help='Relay synthetic audio to OBS and inspect its timing and timestamps.')
    parser.add_argument('--generated-audio', type=Path, help='Previously generated synthetic WAV under data/spikes, copied read-only into this test.')
    parser.add_argument('--expected-audio-sha256', help='Required SHA-256 of the generated synthetic WAV.')
    parser.add_argument('--full-track', action='store_true', help='Follow a generated live track through completion and compare its full duration.')
    parser.add_argument('--inner', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--guard-port', type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--parent-net', type=int, default=0, help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.revoke_source_skip:
        args.revoke_source_during_live=True
    if args.revoke_source_during_live and (not args.live_audio or any((args.control_audio,args.repeat,args.soak_seconds,args.skip,args.manual_skip,args.reconnect,args.edit,args.visual,args.vst2_product,args.generated_audio,args.shared_test_parent))):
        parser.error('Live source revocation requires the single synthetic live-audio scenario.')
    if args.revoke_source_control and (not args.live_audio or not args.tone_long or any((args.revoke_source_during_live,args.control_audio,args.repeat,args.soak_seconds,args.skip,args.manual_skip,args.reconnect,args.edit,args.visual,args.vst2_product,args.generated_audio,args.shared_test_parent))):
        parser.error('Revocation control requires only the long synthetic live-audio scenario.')
    if bool(args.shared_test_parent) != bool(args.synthetic_acestep_root):
        parser.error('Shared data and synthetic ACE-Step root must be supplied together.')
    if args.record_new_generated and not args.shared_test_parent:
        parser.error('Newly generated recording requires the disposable shared dataset.')
    if args.shared_test_parent:
        shared=args.shared_test_parent
        if (not shared.is_absolute() or shared.is_symlink() or not shared.is_dir()
                or shared.resolve().parent != Path('/tmp').resolve()
                or not shared.name.startswith('newsrs-shared-')
                or shared.stat().st_uid != os.getuid() or shared.stat().st_mode & 0o077
                or (not args.inner and any(shared.iterdir()))
                or not args.synthetic_acestep_root.is_absolute()):
            parser.error('Expected a new, empty, dedicated /tmp test directory.')
        if not (args.live_audio and args.generated_audio and args.full_track) or any((
                args.repeat,args.skip,args.manual_skip,args.reconnect,args.edit,args.visual,
                args.vst2_product,args.control_audio,args.soak_seconds,args.observe_transport)):
            parser.error('Shared data requires only the full generated live-audio recording.')
    if not args.run_synthetic_recording:
        parser.error('Explicit synthetic recording opt-in required.')
    if args.control_audio and args.live_audio:
        parser.error('Control audio and live audio are separate experiments.')
    if args.repeat and not args.live_audio:
        parser.error('Repeat experiment requires live audio.')
    if args.soak_seconds is not None and (not 60 <= args.soak_seconds <= 300 or args.soak_seconds % 10 or not args.live_audio or not args.repeat
                                          or any((args.skip,args.manual_skip,args.reconnect,args.edit,args.vst2_product,args.generated_audio,args.slideshow,args.visual_recovery))):
        parser.error('Soak requires 60–300 seconds in steps of 10, repeated live audio and an optional static visual scene.')
    args.soak_seconds = args.soak_seconds or 0
    if args.skip and (not args.live_audio or args.repeat):
        parser.error('Skip experiment requires live audio and excludes repeat.')
    if args.restore_skipped and (not args.skip or not args.live_audio or any((args.repeat,args.manual_skip,args.reconnect,args.edit,args.visual,args.control_audio,args.observe_transport,args.vst2_product,args.generated_audio,args.soak_seconds))):
        parser.error('Restoring a skipped track requires the standalone live skip experiment.')
    if args.manual_skip and (not args.live_audio or args.repeat or args.skip or args.edit or args.visual):
        parser.error('Manual skip requires live audio without repeat, other skip, edit or visual.')
    if not 2 <= args.manual_skip_after <= 5 or (args.manual_skip_after != 2 and not args.manual_skip):
        parser.error('Custom manual-skip timing requires --manual-skip and 2–5 seconds.')
    if args.reconnect and (not args.live_audio or args.repeat or args.skip or args.manual_skip or args.edit or args.visual or args.control_audio):
        parser.error('Reconnect requires live audio without other scenarios.')
    if args.edit and (not args.live_audio or args.skip or args.repeat or args.visual):
        parser.error('Edit experiment requires live audio without repeat, skip or visual.')
    if args.visual and (not args.live_audio or args.control_audio or args.skip):
        parser.error('Visual experiment requires live audio and excludes skip.')
    if args.visual_diagnostic and (not (args.visual and args.live_audio and args.repeat) or
                                   any((args.slideshow,args.visual_recovery,args.vst2_product,args.generated_audio,args.soak_seconds))):
        parser.error('Visual diagnostic requires repeating synthetic audio and visual mode only.')
    if args.slideshow and not (args.visual and args.live_audio and args.repeat and not args.generated_audio):
        parser.error('Slideshow requires repeating synthetic live audio and visual mode.')
    if args.slideshow_stability and not args.slideshow:
        parser.error('Video stability requires the slideshow scenario.')
    if args.overlay_stability and not args.slideshow_stability:
        parser.error('Overlay stability requires the video stability scenario.')
    if args.visual_recovery and not (args.visual and args.live_audio and args.repeat and not args.generated_audio and not args.slideshow):
        parser.error('Visual recovery requires repeating synthetic live audio and visual mode only.')
    if args.vst2_product and not (args.live_audio and args.repeat and not any((args.visual,args.generated_audio,args.slideshow,args.visual_recovery))):
        parser.error('VST2 product test requires repeating synthetic live audio without visual or generated audio.')
    if args.vst2_control and not args.vst2_product:
        parser.error('VST2 control requires the VST2 product test.')
    if args.vst2_diagnostic and not (args.vst2_control and args.vst2_product):
        parser.error('VST2 diagnostic requires the disabled-filter product control.')
    if args.observe_transport and not (args.vst2_control and args.vst2_product and not args.vst2_diagnostic):
        parser.error('Transport observation requires the disabled-filter control without direct capture.')
    if args.tone_long and not (args.vst2_diagnostic or args.observe_transport or args.revoke_source_during_live or args.revoke_source_control):
        parser.error('Long tone requires a VST2 diagnostic, transport observation, or live source revocation.')
    if bool(args.generated_audio) != bool(args.expected_audio_sha256):
        parser.error('Generated audio and its expected SHA-256 must be provided together.')
    if args.full_track and not (args.generated_audio and args.live_audio):
        parser.error('Full-track test requires generated audio and continuous-audio mode.')
    if args.generated_audio:
        if any((args.control_audio, args.repeat, args.skip, args.manual_skip, args.reconnect, args.edit)):
            parser.error('Generated audio excludes the other audio scenarios.')
        if args.visual and not (args.live_audio and args.full_track):
            parser.error('Generated audio with visual output requires a full-track continuous-audio experiment.')
        source=args.generated_audio.resolve(strict=True)
        if (not source.is_relative_to((ROOT/'data/spikes').resolve()) or not stat.S_ISREG(source.stat().st_mode)
                or source.stat().st_size > 20*1024*1024 or not re.fullmatch('[a-f0-9]{64}',args.expected_audio_sha256)
                or hashlib.sha256(source.read_bytes()).hexdigest()!=args.expected_audio_sha256):
            parser.error('Generated reference must be the expected bounded local synthetic file.')
        try:
            with wave.open(str(source),'rb') as audio:
                if (audio.getnchannels(),audio.getsampwidth(),audio.getframerate())!=(2,2,48000) or not 480000<=audio.getnframes()<=2880000:
                    parser.error('Expected 10–60 seconds of stereo 48 kHz PCM WAV.')
        except (wave.Error, EOFError, OSError):
            parser.error('Generated reference is not a readable PCM WAV.')
        args.generated_audio=source
    args.bundle=args.bundle.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}',args.expected_sha256) or hashlib.sha256(args.bundle.read_bytes()).hexdigest()!=args.expected_sha256:
        parser.error('Bundle hash does not match.')
    return args


def inner(args):
    if not 1<=args.guard_port<=65535: raise RuntimeError('Host network guard missing.')
    if not args.parent_net or os.stat('/proc/self/ns/net').st_ino == args.parent_net:
        raise RuntimeError('Private network namespace missing.')
    subprocess.run(['/usr/sbin/ip','link','set','lo','up'],check=True,timeout=5)
    net_info=subprocess.run(['/usr/sbin/ip','-json','link','show'],capture_output=True,text=True,check=True,timeout=5)
    interfaces={entry['ifname'] for entry in json.loads(net_info.stdout)}
    if interfaces!={'lo'}: raise RuntimeError('Unexpected network interfaces.')
    with socket.socket() as check:
        check.settimeout(.5)
        if check.connect_ex(('127.0.0.1',args.guard_port))==0: raise RuntimeError('Host listener reachable.')
    network_inode=str(os.stat('/proc/self/ns/net').st_ino)
    if args.control_audio:
        child=subprocess.run([sys.executable,'-c',OBS_CHILD,str(ROOT/'tools/probes'),'1',network_inode,'0','__default__'],
                             stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=120)
        if child.returncode:
            print(child.stderr[-4000:],file=sys.stderr);print(child.stdout[-10000:],file=sys.stderr)
            raise RuntimeError('Isolated OBS control failed.')
        obs=json.loads(child.stdout)
        if (obs.get('pass') is not True or obs.get('private_network_verified') is not True or
            obs.get('obs_smoke',{}).get('integration',{}).get('audio_recording',{}).get('audio_ok') is not True):
            raise RuntimeError('Control evidence incomplete.')
        print(json.dumps({'control_audio':True,'private_loopback_only':True,'host_guard_unreachable':True,
                          'obs_exited_cleanly':obs['obs_smoke']['obs_exit_code']==0,'obs':obs},ensure_ascii=False,indent=2))
        return 0 if obs['obs_smoke']['obs_exit_code']==0 else 1
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-obs-hls-') as directory:
        root=Path(directory)
        paths={name:root/name for name in ('home','data','config','cache','runtime','installation')}
        for p in paths.values():p.mkdir(mode=0o700)
        env={'HOME':str(paths['home']),'XDG_DATA_HOME':str(paths['data']),'XDG_CONFIG_HOME':str(paths['config']),
             'XDG_CACHE_HOME':str(paths['cache']),'XDG_RUNTIME_DIR':str(paths['runtime']),
             'FLATPAK_USER_DIR':str(paths['installation']),'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent',
             'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps','--assumeyes',str(args.bundle)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',hls.APP,'prototype'],env=env,capture_output=True,text=True,check=True,timeout=20).stdout.strip()
        if not Path(location).resolve().is_relative_to(paths['installation'].resolve()):raise RuntimeError('Unsafe test installation.')
        runner=hls.RUNNER.replace('out.writeframes(pcm)','out.writeframes(pcm*6)').replace("'frames':48000,", "'frames':288000,")
        if args.shared_test_parent:
            original="with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-hls-data-') as directory:"
            if original not in runner: raise RuntimeError('Shared data fixture changed.')
            runner=runner.replace(original,"from contextlib import nullcontext\nwith nullcontext("+repr(str(args.shared_test_parent))+") as directory:",1)
            ready_marker="    print(json.dumps({'phase':'ready','port':port,"
            if ready_marker not in runner: raise RuntimeError('Shared data readiness fixture changed.')
            setup="""    import threading,time,uuid
    def synthetic_ace():
     try:
      deadline=time.monotonic()+120
      while not (root.parent/'start-ace').is_file():
       if time.monotonic()>deadline: raise RuntimeError('Host watcher did not start')
       time.sleep(.1)
      check(client.post('/api/v1/music/acestep/settings',json={'root':ACE_ROOT,'expected_token':None,'confirmed':True}))
      check(client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}))
      request={'request_key':str(uuid.uuid4()),'lyric_document_id':lyric['id'],'lyric_revision_id':lyric['current']['id'],
               'style':'Czech melodic pop, piano','duration_seconds':45,'steps':32,'seed':42,'model':'acestep-v15-turbo'}
      queued=check(client.post('/api/v1/music/jobs',json=request))
      if not queued.get('created') or queued.get('worker_mode')!='external':raise RuntimeError('ACE job not queued externally')
      (root.parent/'ace-job.json').write_text(json.dumps({'job_id':queued['job_id']}))
     except Exception as error:
      (root.parent/'ace-error.txt').write_text(str(error)[:500])
    threading.Thread(target=synthetic_ace,daemon=True).start()
    (root.parent/'ready').touch()
""".replace('ACE_ROOT',repr(str(args.synthetic_acestep_root)))
            runner=runner.replace(ready_marker,setup+ready_marker,1)
            if args.record_new_generated:
                insertion="    print(json.dumps({'phase':'ready','port':port,"
                wait_new="""    deadline=time.monotonic()+300
    while not (root.parent/'ace-complete').is_file():
     if (root.parent/'ace-error.txt').exists() or time.monotonic()>deadline:raise RuntimeError('Generated job did not complete')
     time.sleep(.1)
    generated_id=json.loads((root.parent/'ace-job.json').read_text())['job_id']
    if str(uuid.UUID(generated_id))!=generated_id:raise RuntimeError('Invalid generated job')
    check(client.post(f'/api/v1/tracks/{generated_id}/decisions',json={'decision':'approved','expected_sequence':0}),201)
    old=check(client.get('/api/v1/playlist'))
    if len(old['entries'])!=1:raise RuntimeError('Unexpected initial playlist')
    changed=check(client.post('/api/v1/playlist/entries/'+old['entries'][0]['id']+'/remove',json={'expected_revision':old['revision']}))
    check(client.post('/api/v1/playlist/entries',json={'artifact_id':generated_id,'expected_revision':changed['revision']}),201)
    current=check(client.get('/api/v1/playlist'))
    if len(current['entries'])!=1 or current['entries'][0]['artifact_id']!=generated_id:raise RuntimeError('New song not in playlist')
"""
                if insertion not in runner:raise RuntimeError('New generation readiness fixture changed.')
                runner=runner.replace(insertion,wait_new+insertion,1)
        if args.tone_long:
            if 'out.writeframes(pcm*6)' not in runner or "'frames':288000," not in runner:
                raise RuntimeError('Long tone fixture mismatch.')
            runner=runner.replace('out.writeframes(pcm*6)','out.writeframes(pcm*30)',1).replace("'frames':288000,", "'frames':1440000,",1)
        if args.vst2_product:
            if runner.count('int(8192*math.sin') != 2:raise RuntimeError('VST audio fixture mismatch.')
            runner=runner.replace('int(8192*math.sin','int(24576*math.sin')
            control="    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
            toggles="""    for expected_enabled in (False,True,False):
     command=json.loads(sys.stdin.readline())
     if (set(command)!= {'port','password','enabled'} or type(command['port']) is not int or not 1<=command['port']<=65535
       or not isinstance(command['password'],str) or not 1<=len(command['password'])<=200 or command['enabled'] is not expected_enabled):raise RuntimeError('Invalid synthetic VST command')
     credentials={'port':command['port'],'password':command['password'],'source_name':'Synthetic HLS'}
     snapshot=check(client.post('/api/v1/obs/vst/inspect',json=credentials))
     filters=[f for f in snapshot['filters'] if f['name']=='NewsRS synthetic VST2']
     if len(filters)!=1:raise RuntimeError('Synthetic VST filter missing')
     filt=filters[0]
     result=check(client.post('/api/v1/obs/vst/toggle',json={**credentials,'source_uuid':snapshot['source_uuid'],
      'filter_name':filt['name'],'expected_settings_sha256':filt['settings_sha256'],'expected_index':filt['index'],
      'expected_enabled':filt['enabled'],'expected_stream_active':snapshot['stream_active'],
      'expected_recording_active':snapshot['recording_active'],'enabled':expected_enabled,'confirmed':True}))
     if result.get('outcome') not in ('changed','unchanged'):raise RuntimeError('Synthetic VST toggle failed')
     print(json.dumps({'phase':'vst-toggled','enabled':expected_enabled,'outcome':result['outcome']}),flush=True)
"""
            if control not in runner:raise RuntimeError('VST control fixture mismatch.')
            if args.vst2_control:
                toggles=toggles.replace('for expected_enabled in (False,True,False):','for expected_enabled in (False,False,False):',1)
            runner=runner.replace(control,toggles+control,1)
        expected_frames="'frames':1440000," if args.tone_long else "'frames':288000,"
        if runner==hls.RUNNER or expected_frames not in runner:raise RuntimeError('Test fixture mismatch.')
        reference_pcm=None
        fixture=None
        if args.generated_audio:
            fixture=root/'generated-fixture';fixture.mkdir(mode=0o700)
            copied=fixture/'reference.wav';shutil.copyfile(args.generated_audio,copied);copied.chmod(0o600)
            if hashlib.sha256(copied.read_bytes()).hexdigest()!=args.expected_audio_sha256:
                raise RuntimeError('Generated reference changed while copying.')
            reference_pcm=decode_reference(copied)
            insertion="   artifact.chmod(0o600);raw=artifact.read_bytes()"
            if insertion not in runner:raise RuntimeError('Generated artifact fixture mismatch.')
            replacement=(f"   try: writable=os.open({str(copied)!r},os.O_WRONLY|os.O_NOFOLLOW)\n"
                         "   except OSError: pass\n"
                         "   else:\n    os.close(writable);raise RuntimeError('Generated reference is writable')\n"
                         f"   shutil.copyfile({str(copied)!r},artifact)\n"
                         "   with wave.open(str(artifact),'rb') as generated: generated_frames=generated.getnframes()\n" + insertion + "\n"
                         f"   if hashlib.sha256(raw).hexdigest()!={args.expected_audio_sha256!r}:raise RuntimeError('Generated reference hash mismatch')")
            runner=runner.replace(insertion,replacement,1).replace("'frames':288000,", "'frames':generated_frames,",1)
            ready_extra="'phase':'ready','reference_read_only_confirmed':True,"
            if args.live_audio:
                ready_extra += "'live_entry':check(client.get('/api/v1/playlist'))['entries'][0]['id'],'live_title':check(client.get('/api/v1/playlist'))['entries'][0]['title'],"
            runner=runner.replace("'phase':'ready','port':port,", ready_extra+"'port':port,",1)
        if args.visual:
            anchor="   selected_source='flatpak_runtime' if runtime_choice_status==200 else 'system'"
            setup="""   import struct,zlib
   def chunk(kind,data):
    return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
   png=b'\\x89PNG\\r\\n\\x1a\\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\\x00\\xf0\\x20\\x20'))+chunk(b'IEND',b'')
   visual_asset=check(client.post('/api/v1/visual/assets',content=png,headers={'Content-Type':'application/octet-stream','X-NewsRS-Title':'Synthetic'}),201)
   visual_scene=check(client.post('/api/v1/visual/scenes',json={'name':'Synthetic','items':[{'asset_id':visual_asset['id'],'fit':'cover','duration_seconds':60}]}),201)
   visual_started=check(client.post('/api/v1/obs/visual-bridge/start',json={'scene_id':visual_scene['id'],'allow_local_clients':True,'allow_current':True}))
   if visual_started['status']!='running':raise RuntimeError('Packaged visual bridge did not start')
"""
            if args.slideshow:
                original="   visual_scene=check(client.post('/api/v1/visual/scenes',json={'name':'Synthetic','items':[{'asset_id':visual_asset['id'],'fit':'cover','duration_seconds':60}]}),201)"
                slideshow_setup="""   blue_png=b'\\x89PNG\\r\\n\\x1a\\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\\x00\\x20\\x20\\xf0'))+chunk(b'IEND',b'')
   blue_asset=check(client.post('/api/v1/visual/assets',content=blue_png,headers={'Content-Type':'application/octet-stream','X-NewsRS-Title':'Blue'}),201)
   green=bytes((32,220,32))*64*36;yellow=bytes((220,220,32))*64*36
   raw_video=b''.join((green if (i//6)%2==0 else yellow) for i in range(24))
   video=subprocess.run([ffmpeg,'-nostdin','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','64x36','-r','12','-i','pipe:0',
    '-an','-c:v','libvpx','-deadline','realtime','-cpu-used','8','-g','12','-b:v','250k','-f','webm','pipe:1'],
    input=raw_video,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=20).stdout
   if len(video)>1000000:raise RuntimeError('Unexpected synthetic video size')
   video_asset=check(client.post('/api/v1/visual/assets',content=video,headers={'Content-Type':'application/octet-stream','X-NewsRS-Title':'Video'}),201)
   visual_scene=check(client.post('/api/v1/visual/scenes',json={'name':'Synthetic slideshow','items':[
    {'asset_id':visual_asset['id'],'fit':'cover','duration_seconds':3},
    {'asset_id':video_asset['id'],'fit':'cover','duration_seconds':4},
    {'asset_id':blue_asset['id'],'fit':'cover','duration_seconds':3}]}),201)"""
                if args.slideshow_stability:
                    old="""[\n    {'asset_id':visual_asset['id'],'fit':'cover','duration_seconds':3},
    {'asset_id':video_asset['id'],'fit':'cover','duration_seconds':4},
    {'asset_id':blue_asset['id'],'fit':'cover','duration_seconds':3}]"""
                    if slideshow_setup.count(old)!=1:raise RuntimeError('Video stability scene fixture mismatch.')
                    slideshow_setup=slideshow_setup.replace(old,"[{'asset_id':video_asset['id'],'fit':'cover','duration_seconds':60}]",1)
                    if args.overlay_stability:
                        old_items="'items':[{'asset_id':video_asset['id'],'fit':'cover','duration_seconds':60}]"
                        new_items="'items':[],'overlays':[{'asset_id':video_asset['id'],'x_percent':0,'y_percent':0,'width_percent':100,'opacity_percent':100}]"
                        if slideshow_setup.count(old_items)!=1:raise RuntimeError('Video overlay fixture mismatch.')
                        slideshow_setup=slideshow_setup.replace(old_items,new_items,1)
                if original not in setup:raise RuntimeError('Slideshow fixture mismatch.')
                setup=setup.replace(original,slideshow_setup,1)
            if args.visual_recovery:
                setup += """   visual_original=root/'visual-assets'/(visual_asset['id']+'.bin')
   visual_held=root/'held-synthetic-image.bin'
   if visual_original.read_bytes()!=png or visual_held.exists():raise RuntimeError('Unexpected synthetic visual fixture')
   os.replace(visual_original,visual_held)
   if client.get('/api/v1/visual/assets/'+visual_asset['id']+'/content').status_code!=404:raise RuntimeError('Synthetic visual is still accessible')
"""
                control="    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
                restore="""    if sys.stdin.readline().strip()!='restore-visual':raise RuntimeError('Invalid visual restore control')
    if visual_original.exists() or visual_held.read_bytes()!=png:raise RuntimeError('Synthetic visual restore fixture changed')
    os.replace(visual_held,visual_original)
    restored=client.get('/api/v1/visual/assets/'+visual_asset['id']+'/content')
    if restored.status_code!=200 or restored.content!=png:raise RuntimeError('Synthetic visual restore failed')
    print(json.dumps({'phase':'visual-restored','content_status':200,'content_matches':True}),flush=True)
"""
                if control not in runner:raise RuntimeError('Visual restore control fixture mismatch.')
                runner=runner.replace(control,restore+control,1)
            ready_anchor = "'phase':'ready','reference_read_only_confirmed':True," if args.generated_audio else "'phase':'ready','port':port,"
            if anchor not in runner or ready_anchor not in runner:raise RuntimeError('Visual fixture mismatch.')
            ready_visual = ("'phase':'ready','visual_port':visual_started['port'],'visual_scene':visual_scene['id'],"
                            + ("'reference_read_only_confirmed':True," if args.generated_audio else "'port':port,"))
            runner=runner.replace(anchor,setup+anchor,1).replace(ready_anchor,ready_visual,1)
            stop_anchor="   if check(client.post('/api/v1/obs/hls-bridge/stop'))['status']!='stopped':raise RuntimeError('Bridge did not stop')"
            if stop_anchor not in runner:raise RuntimeError('Visual stop fixture mismatch.')
            runner=runner.replace(stop_anchor,"   if check(client.post('/api/v1/obs/visual-bridge/stop'))['status']!='stopped':raise RuntimeError('Visual bridge did not stop')\n"+stop_anchor,1)
        if args.repeat:
            old="   selected_source='flatpak_runtime' if runtime_choice_status==200 else 'system'"
            new="   check(client.put('/api/v1/playlist/rules',json={'repeat':True,'skip_invalid':False,'expected_revision':0}))\n"+old
            if old not in runner:raise RuntimeError('Repeat fixture mismatch.')
            runner=runner.replace(old,new,1)
        if args.skip or args.manual_skip or args.reconnect or args.revoke_source_skip:
            old="   selected_source='flatpak_runtime' if runtime_choice_status==200 else 'system'"
            setup="""   job2,_=queue.enqueue('flatpak-live-skip-second',JobSpec(lyric['current']['id'],'yue2','synthetic',10,42))
   lease2=queue.claim();artifact2=folder/(job2.id+'.wav')
   with wave.open(str(artifact2),'wb') as out:
    out.setparams((2,2,48000,0,'NONE','not compressed'))
    pcm2=b''.join(struct.pack('<hh',int(8192*math.sin(2*math.pi*660*i/48000)),int(8192*math.sin(2*math.pi*440*i/48000))) for i in range(48000))
    out.writeframes(pcm2*6)
   artifact2.chmod(0o600);raw2=artifact2.read_bytes()
   queue.finish_artifact(job2.id,lease2.token,hashlib.sha256(raw2).hexdigest(),{'bytes':len(raw2),'frames':288000,'sample_rate':48000,'channels':2,'sample_width':2})
   check(client.post(f'/api/v1/tracks/{job2.id}/decisions',json={'decision':'approved','expected_sequence':0}),201)
   check(client.post('/api/v1/playlist/entries',json={'artifact_id':job2.id,'expected_revision':1}),201)
   check(client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}))
"""
            if args.revoke_source_skip:
                second_source="""   feed2=check(client.post('/api/v1/feeds',json={'title':'Druhy fiktivni zdroj','url':'https://example.org/second-rss'}),201)
   xml2=b'<rss><channel><item><guid>synthetic-second</guid><title>Druha zkusebni zprava</title></item></channel></rss>'
   with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml2,None,None,url)):
    check(client.post(f"/api/v1/feeds/{feed2['id']}/refresh"))
   article2=next(item for item in check(client.get('/api/v1/articles')) if item['feed_id']==feed2['id'])
   check(client.post(f"/api/v1/articles/{article2['id']}/decision",json={'decision':'selected'}))
   lyric2=check(client.post('/api/v1/lyrics',json={'article_id':article2['id'],'article_revision_id':article2['current_revision_id'],'title':'Druhy zkusebni text','body':'Druhy testovaci text.'}),201)
   lyric2=check(client.post(f"/api/v1/lyrics/{lyric2['id']}/approval",json={'expected_revision_id':lyric2['current']['id']}))
"""
                setup=second_source+setup.replace("JobSpec(lyric['current']['id']", "JobSpec(lyric2['current']['id']",1)
            if old not in runner or "'revision':1,'entries':1" not in runner or 'len(paths)!=1' not in runner:
                raise RuntimeError('Skip fixture mismatch.')
            runner=runner.replace(old,setup+old,1).replace("'revision':1,'entries':1", "'revision':2,'entries':2",1).replace('len(paths)!=1','len(paths)!=2',1)
            anchor="    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
            before="""    skipped_entry=check(client.get('/api/v1/playlist'))['entries'][0]['id']
    check(client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'rejected','expected_sequence':1}),201)
    print(json.dumps({'phase':'skip_ready','entry_id':skipped_entry}),flush=True)
"""
            if anchor not in runner:raise RuntimeError('Skip coordination fixture mismatch.')
            if args.revoke_source_skip:
                runner=runner.replace("'phase':'ready','port':port,", "'phase':'ready','port':port,'revoke_first':check(client.get('/api/v1/playlist'))['entries'][0]['id'],'revoke_second':check(client.get('/api/v1/playlist'))['entries'][1]['id'],",1)
            elif args.skip:
                runner=runner.replace(anchor,before+anchor,1)
                if args.restore_skipped:
                    restore="""    if sys.stdin.readline().strip()!='restore-skipped':raise RuntimeError('Invalid restore control')
    check(client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':2}),201)
    print(json.dumps({'phase':'skip-restored','entry_id':skipped_entry}),flush=True)
"""
                    runner=runner.replace(anchor,restore+anchor,1)
            elif args.manual_skip:
                runner=runner.replace("'phase':'ready','port':port,", "'phase':'ready','port':port,'manual_first':check(client.get('/api/v1/playlist'))['entries'][0]['id'],",1)
                manual="""    if sys.stdin.readline().strip()!='manual_skip':raise RuntimeError('Invalid manual skip control')
    before=check(client.get('/api/v1/playlist'))
    current=check(client.get('/api/v1/obs/hls-bridge/live-control'))
    if current.get('state')!='playing' or current.get('entry_id')!=before['entries'][0]['id']:raise RuntimeError('Unexpected current track')
    result=check(client.post('/api/v1/obs/hls-bridge/live-skip',json={'playback_id':current['playback_id']}))
    if result!={'state':'accepted'} or check(client.get('/api/v1/playlist'))!=before:raise RuntimeError('Manual skip failed')
    print(json.dumps({'phase':'manual_skipped','accepted':True,'playlist_unchanged':True}),flush=True)
"""
                runner=runner.replace(anchor,manual+anchor,1)
            else:
                runner=runner.replace("'phase':'ready','port':port,", "'phase':'ready','port':port,'reconnect_second':check(client.get('/api/v1/playlist'))['entries'][1]['id'],",1)
        if args.edit:
            old="   selected_source='flatpak_runtime' if runtime_choice_status==200 else 'system'"
            setup="""   for number,left,right in ((2,880,990),(3,660,440)):
    extra,_=queue.enqueue('flatpak-edit-'+str(number),JobSpec(lyric['current']['id'],'yue2','synthetic',10,42))
    extra_lease=queue.claim();extra_file=folder/(extra.id+'.wav')
    with wave.open(str(extra_file),'wb') as out:
     out.setparams((2,2,48000,0,'NONE','not compressed'))
     extra_pcm=b''.join(struct.pack('<hh',int(8192*math.sin(2*math.pi*left*i/48000)),int(8192*math.sin(2*math.pi*right*i/48000))) for i in range(48000))
     out.writeframes(extra_pcm*6)
    extra_file.chmod(0o600);extra_raw=extra_file.read_bytes()
    queue.finish_artifact(extra.id,extra_lease.token,hashlib.sha256(extra_raw).hexdigest(),{'bytes':len(extra_raw),'frames':288000,'sample_rate':48000,'channels':2,'sample_width':2})
    check(client.post(f'/api/v1/tracks/{extra.id}/decisions',json={'decision':'approved','expected_sequence':0}),201)
    check(client.post('/api/v1/playlist/entries',json={'artifact_id':extra.id,'expected_revision':number-1}),201)
   edit_ids=[item['id'] for item in check(client.get('/api/v1/playlist'))['entries']]
   if len(edit_ids)!=3:raise RuntimeError('Unexpected edit fixture')
"""
            if old not in runner or "'revision':1,'entries':1" not in runner or 'len(paths)!=1' not in runner:
                raise RuntimeError('Edit fixture mismatch.')
            runner=runner.replace(old,setup+old,1).replace("'revision':1,'entries':1", "'revision':3,'entries':3",1).replace('len(paths)!=1','len(paths)!=3',1)
            runner=runner.replace("'phase':'ready','port':port,", "'phase':'ready','port':port,'edit_first':edit_ids[0],",1)
            anchor="    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')"
            before="""    if sys.stdin.readline().strip()!='edit':raise RuntimeError('Invalid edit control')
    reordered=check(client.put('/api/v1/playlist/order',json={'entry_ids':[edit_ids[0],edit_ids[2],edit_ids[1]],'expected_revision':3}))
    check(client.post('/api/v1/playlist/entries/'+edit_ids[1]+'/remove',json={'expected_revision':reordered['revision']}))
    print(json.dumps({'phase':'edited','reordered':True,'removed':True}),flush=True)
"""
            if anchor not in runner:raise RuntimeError('Edit coordination fixture mismatch.')
            runner=runner.replace(anchor,before+anchor,1)
        # Fail before launching an application if generated test code is invalid.
        compile(runner, '<packaged HLS test runner>', 'exec')
        common=['--sandbox','--no-session-bus','--nodevice=all','--nosocket=wayland','--nosocket=x11','--nosocket=fallback-x11','--nosocket=pulseaudio']
        if args.shared_test_parent: common.append('--filesystem='+str(args.shared_test_parent)+':rw')
        if fixture:common.append('--filesystem='+str(fixture)+':ro')
        command=['flatpak','run','--user','--branch=prototype',*common,'--share=network','--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',hls.APP,'-c',runner]
        process=None;recovery_listener=None;transport_relay=None
        with tempfile.TemporaryFile(mode='w+t') as errors:
            try:
                process=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,text=True,start_new_session=True,bufsize=1)
                ready=hls.read_event(process, timeout=360 if args.record_new_generated else 90)
                port=ready.get('port')
                if (ready.get('phase')!='ready' or type(port) is not int or not 1<=port<=65535 or
                    ready.get('application_name')!=hls.APP or ready.get('marker_regular') is not True or
                    ready.get('runtime_ref')!='runtime/org.freedesktop.Platform/x86_64/26.08' or
                    ready.get('runtime_choice_status')!=200 or ready.get('selected_source')!='flatpak_runtime' or
                    (args.generated_audio and ready.get('reference_read_only_confirmed') is not True)):
                    raise RuntimeError('Invalid packaged HLS result.')
                if args.skip:
                    skip_ready=hls.read_event(process)
                    if skip_ready.get('phase')!='skip_ready' or not re.fullmatch('[0-9a-f-]{36}',str(skip_ready.get('entry_id'))):
                        raise RuntimeError('Skip setup failed.')
                if args.visual_recovery or args.vst2_product:
                    recovery_listener=socket.socket();recovery_listener.bind(('127.0.0.1',0));recovery_listener.listen(1);recovery_listener.settimeout(60)
                if args.observe_transport:
                    transport_relay=ts_timing_observer.LoopbackRelay(port,root/'observed-synthetic.ts');transport_relay.start()
                reference_digest=args.expected_audio_sha256
                if args.record_new_generated:
                    generated_id=json.loads((args.shared_test_parent/'ace-job.json').read_text())['job_id']
                    if not re.fullmatch(r'[0-9a-f-]{36}',str(generated_id)):raise RuntimeError('Invalid generated reference identity.')
                    generated=args.shared_test_parent/'data'/'music-artifacts'/(generated_id+'.wav')
                    if generated.is_symlink() or not generated.is_file() or generated.stat().st_size>20*1024*1024:
                        raise RuntimeError('Invalid generated reference file.')
                    reference_digest=hashlib.sha256(generated.read_bytes()).hexdigest()
                    reference_pcm=decode_reference(generated)
                experiment=generated_audio_experiment(OBS_EXPERIMENT,reference_pcm,args.full_track) if reference_pcm is not None else OBS_EXPERIMENT
                if args.vst2_product:
                    allowed="'SetRecordDirectory','GetRecordDirectory','StartRecord'"
                    anchor="  recorded=None"
                    setup="""  await call('CreateSourceFilter',{'sourceName':'Synthetic HLS','filterName':'NewsRS synthetic VST2','filterKind':'vst_filter',
   'filterSettings':{'plugin_path':'/work/vst/compressor-stereo.so'}})
  info=await call('GetSourceFilter',{'sourceName':'Synthetic HLS','filterName':'NewsRS synthetic VST2'})
  if info.get('filterKind')!='vst_filter' or (info.get('filterSettings') or {}).get('plugin_path')!='/work/vst/compressor-stereo.so':raise RuntimeError('Unexpected synthetic VST filter')
  def product_vst(enabled):
   import socket
   payload=json.dumps({'port':config['port'],'password':config['password'],'enabled':enabled}).encode()+b'\\n'
   with socket.create_connection(('127.0.0.1',SIGNAL_PORT),timeout=15) as signal:
    signal.sendall(payload);answer=signal.recv(128)
   if answer!=b'ok\\n':raise RuntimeError('Packaged VST toggle failed')
  product_vst(False)
""".replace('SIGNAL_PORT',str(recovery_listener.getsockname()[1]))
                    if allowed not in experiment or anchor not in experiment:raise RuntimeError('VST OBS fixture mismatch.')
                    experiment=experiment.replace(allowed,"'SetRecordDirectory','GetRecordDirectory','CreateSourceFilter','GetSourceFilter','StartRecord'",1).replace(anchor,setup+anchor,1)
                    experiment=add_vst_recording_check(experiment,negative_control=args.vst2_control)
                    if args.vst2_diagnostic:experiment=add_tone_diagnostic(experiment,long_tone=args.tone_long)
                    if args.observe_transport:experiment=add_transport_diagnostic(experiment)
                    experiment='NEWSRS_PACKAGED_VST_MARKER=True\n'+experiment.replace('run(),timeout=35','run(),timeout=85',1)
                if args.visual:
                    visual_port=ready.get('visual_port'); visual_scene=ready.get('visual_scene')
                    if type(visual_port) is not int or not 1<=visual_port<=65535 or not re.fullmatch('[0-9a-f-]{36}',str(visual_scene)):
                        raise RuntimeError('Invalid packaged visual setup.')
                    experiment=experiment.replace("'SetRecordDirectory','GetRecordDirectory','StartRecord'", "'SetRecordDirectory','GetRecordDirectory','GetSourceScreenshot','StartRecord'",1)
                    anchor="  source=await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic HLS'"
                    visual="""  await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic visual','inputKind':'browser_source',
   'inputSettings':{'url':'http://127.0.0.1:VISUAL_PORT/?newsrs_visual_scene=VISUAL_SCENE&now_playing=1','width':640,'height':360},'sceneItemEnabled':True})
  await asyncio.sleep(5)
  import base64
  screenshot=await call('GetSourceScreenshot',{'sourceName':'Synthetic visual','imageFormat':'png','imageWidth':64,'imageHeight':36})
  encoded=base64.b64decode(screenshot['imageData'].split(',',1)[1],validate=True)
  rgba=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','image2pipe','-i','pipe:0','-frames:v','1','-f','rawvideo','-pix_fmt','rgba','pipe:1'],input=encoded,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,check=True).stdout
  visual_red=sum(1 for i in range(0,len(rgba),4) if rgba[i]>200 and rgba[i+1]<70 and rgba[i+2]<70 and rgba[i+3]>200)
  if len(rgba)!=64*36*4 or visual_red<2000:raise RuntimeError('Packaged visual scene did not render')
""".replace('VISUAL_PORT',str(visual_port)).replace('VISUAL_SCENE',visual_scene)
                    if args.slideshow:
                        visual=visual.replace("if len(rgba)!=64*36*4 or visual_red<2000:","if len(rgba)!=64*36*4:",1)
                    if args.visual_recovery:
                        old="  if len(rgba)!=64*36*4 or visual_red<2000:raise RuntimeError('Packaged visual scene did not render')"
                        fallback="""  fallback_light=sum(1 for i in range(0,len(rgba),4) if min(rgba[i:i+3])>100 and rgba[i+3]>200)
  if len(rgba)!=64*36*4 or visual_red>100 or fallback_light<3:raise RuntimeError('Synthetic visual fallback not observed')
  import socket
  with socket.create_connection(('127.0.0.1',SIGNAL_PORT),timeout=15) as signal:
   signal.sendall(b'restore');answer=signal.recv(16)
  if answer!=b'restored':raise RuntimeError('Synthetic visual restore was not confirmed')
""".replace('SIGNAL_PORT',str(recovery_listener.getsockname()[1]))
                        if old not in visual:raise RuntimeError('Visual fallback fixture mismatch.')
                        visual=visual.replace(old,fallback,1)
                    result_anchor = "'generated_audio_similarity':comparison," if args.generated_audio else "'matching_stereo_windows':good,"
                    if anchor not in experiment or result_anchor not in experiment:raise RuntimeError('Visual OBS fixture mismatch.')
                    experiment=experiment.replace(anchor,visual+anchor,1).replace(result_anchor, "'visual_red_pixels':visual_red,"+result_anchor,1)
                    if args.generated_audio:
                        experiment=add_recorded_visual_check(experiment)
                    if args.slideshow:
                        experiment=(add_video_stability_recording_check(experiment) if args.slideshow_stability
                                    else add_slideshow_recording_check(experiment))
                        if 'run(),timeout=35' not in experiment:raise RuntimeError('Slideshow timeout fixture mismatch.')
                        experiment=experiment.replace('run(),timeout=35','run(),timeout=60',1)
                    if args.visual_recovery:
                        experiment=add_visual_recovery_recording_check(experiment)
                        experiment=experiment.replace("'visual_red_pixels':visual_red,", "'fallback_light_pixels':fallback_light,'visual_red_pixels':visual_red,",1)
                        experiment='NEWSRS_VISUAL_RECOVERY_MARKER=True\n'+experiment.replace('run(),timeout=35','run(),timeout=85',1)
                if args.live_audio:
                    experiment=experiment.replace('/hls/index.m3u8', '/live/audio.ts').replace("'input_format':'hls'", "'input_format':'mpegts','ffmpeg_options':'probesize=32768 analyzeduration=0'")
                    if '/live/audio.ts' not in experiment or "'input_format':'mpegts'" not in experiment:raise RuntimeError('Live test fixture mismatch.')
                    if args.observe_transport:
                        address="f'http://127.0.0.1:{port}/live/audio.ts'"
                        if address not in experiment:raise RuntimeError('Transport source fixture mismatch.')
                        experiment=experiment.replace(address,repr(f'http://127.0.0.1:{transport_relay.port}/live/audio.ts'),1)
                    if args.generated_audio:
                        live_entry=ready.get('live_entry')
                        if not re.fullmatch(r'[a-f0-9-]{36}',str(live_entry)):raise RuntimeError('Invalid synthetic playlist entry.')
                        anchor='   await asyncio.sleep(8)'
                        replacement=("   await asyncio.sleep(5)\n   import urllib.request\n"
                            "   with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: live_status=json.loads(response.read())\n"
                            f"   if live_status.get('phase')!='sending' or live_status.get('entry_id')!={live_entry!r}:raise RuntimeError('Expected generated track is not being sent')\n")
                        if args.full_track:
                            replacement+=("   for _ in range(140):\n"
                                "    await asyncio.sleep(.5)\n"
                                "    with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: final_live_status=json.loads(response.read())\n"
                                "    if final_live_status.get('phase')=='waiting' and final_live_status.get('entry_id') is None and final_live_status.get('skipped')==0:break\n"
                                f"    if final_live_status.get('phase') not in ('sending','starting') or (final_live_status.get('phase')=='sending' and final_live_status.get('entry_id')!={live_entry!r}):raise RuntimeError('Unexpected live status before completion')\n"
                                "   else:raise RuntimeError('Track did not complete in time')\n"
                                "   await asyncio.sleep(2)\n"
                                "   with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: final_live_status=json.loads(response.read())\n"
                                "   if final_live_status.get('phase')!='waiting' or final_live_status.get('entry_id') is not None or final_live_status.get('skipped')!=0:raise RuntimeError('Unexpected state after track completed')")
                            experiment='NEWSRS_FULL_TRACK_MARKER=True\n'+experiment.replace('run(),timeout=35','run(),timeout=85',1)
                        else:
                            replacement+="   await asyncio.sleep(3)"
                        if anchor not in experiment or "'generated_audio_similarity':comparison" not in experiment:
                            raise RuntimeError('Generated live status fixture mismatch.')
                        experiment=experiment.replace(anchor,replacement,1).replace("'generated_audio_similarity':comparison", "'live_status':live_status,'generated_audio_similarity':comparison",1)
                        if args.full_track:
                            experiment=experiment.replace("'live_status':live_status,", "'live_status':live_status,'final_live_status':final_live_status,",1)
                if args.reconnect:
                    second=ready.get('reconnect_second')
                    if not re.fullmatch('[0-9a-f-]{36}',str(second)):raise RuntimeError('Reconnect fixture missing')
                    old='   await asyncio.sleep(8)'
                    new="""   import urllib.request
   async def phase(expected,entry=None):
    for _ in range(200):
     with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as reply: state=json.loads(reply.read())
     if state.get('phase')==expected and (entry is None or state.get('entry_id')==entry):return
     await asyncio.sleep(.1)
    raise RuntimeError('Expected bridge phase not observed: '+expected)
   await phase('sending',SECOND_ID)
   await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':False})
   await phase('idle')
   await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':True})
   await phase('sending',SECOND_ID)
   await asyncio.sleep(7)""".replace('SECOND_ID',repr(second))
                    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
                    replacement="""  swapped=[i for i,(l440,l660,r440,r660) in enumerate(windows) if l660>300 and r440>300 and l660>4*l440 and r440>4*r660]
  if not good or not swapped or min(swapped)<=min(good):raise RuntimeError('reconnected track tones missing or out of order')"""
                    if old not in experiment or check not in experiment or "'matching_stereo_windows':good," not in experiment:
                        raise RuntimeError('Reconnect OBS fixture mismatch.')
                    experiment=experiment.replace(old,new,1).replace(check,replacement,1).replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'following_swapped_windows':swapped,'resumed_second_track':True,",1).replace('run(),timeout=35','run(),timeout=60',1)
                if args.manual_skip:
                    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
                    replacement="""  swapped=[i for i,(l440,l660,r440,r660) in enumerate(windows) if l660>300 and r440>300 and l660>4*l440 and r440>4*r660]
  if not good or not swapped or min(swapped)<=min(good):raise RuntimeError('manual skip tone transition missing')"""
                    if check not in experiment or "'matching_stereo_windows':good," not in experiment:raise RuntimeError('Manual skip OBS fixture mismatch.')
                    experiment=experiment.replace('   await asyncio.sleep(8)','   await asyncio.sleep(12)',1).replace(check,replacement,1).replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'following_swapped_windows':swapped,",1)
                if args.revoke_source_skip:
                    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
                    replacement="""  swapped=[i for i,(l440,l660,r440,r660) in enumerate(windows) if l660>300 and r440>300 and l660>4*l440 and r440>4*r660]
  if not good or not swapped or min(swapped)<=min(good):raise RuntimeError('revocation transition missing from recording')"""
                    if check not in experiment or "'matching_stereo_windows':good," not in experiment:raise RuntimeError('Revocation skip fixture mismatch.')
                    experiment=experiment.replace('   await asyncio.sleep(8)','   await asyncio.sleep(12)',1).replace(check,replacement,1).replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'following_swapped_windows':swapped,",1)
                if args.edit:
                    old="   await asyncio.sleep(8)"
                    if old not in experiment or "round(mag(1,660),2)])" not in experiment:
                        raise RuntimeError('Edit OBS fixture mismatch.')
                    experiment=experiment.replace(old,"   await asyncio.sleep(16)",1)
                    experiment=experiment.replace("round(mag(1,660),2)])", "round(mag(1,660),2),round(mag(0,880),2),round(mag(1,990),2)])",1)
                    experiment=experiment.replace('for i,(l440,l660,r440,r660) in enumerate(windows)', 'for i,(l440,l660,r440,r660,_,_) in enumerate(windows)',1)
                    experiment=experiment.replace("  if not good:raise RuntimeError('stereo tones missing from recording')", """  swapped=[i for i,(l440,l660,r440,r660,_,_) in enumerate(windows) if l660>300 and r440>300 and l660>4*l440 and r440>4*r660]
  removed=[i for i,(_,_,_,_,l880,r990) in enumerate(windows) if l880>300 and r990>300]
  if not good or not swapped or removed or min(good)>=min(swapped):raise RuntimeError('Edited playlist tones missing or out of order')
""",1)
                    experiment=experiment.replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'following_swapped_windows':swapped,'removed_tone_windows':removed,",1)
                if args.repeat and not args.vst2_product:
                    old="   await asyncio.sleep(8)"
                    new="   await asyncio.sleep(2)\n   import urllib.request\n   with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: live_status=json.loads(response.read())\n   if live_status.get('phase')!='sending' or not live_status.get('entry_id'):raise RuntimeError('Live status mismatch')\n   await asyncio.sleep(12)"
                    check="  if not good:raise RuntimeError('stereo tones missing from recording')"
                    if old not in experiment or check not in experiment:raise RuntimeError('Repeat OBS fixture mismatch.')
                    experiment=experiment.replace(old,new,1).replace(check,"  if not good or not any(i>=18 for i in good):raise RuntimeError('repeat stereo tones missing from recording')",1)
                    if "'matching_stereo_windows':good," not in experiment:raise RuntimeError('Repeat output fixture mismatch.')
                    experiment=experiment.replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'live_status':live_status,",1)
                    if args.visual_recovery:
                        if '   await asyncio.sleep(12)' not in experiment:raise RuntimeError('Recovery timing fixture mismatch.')
                        experiment=experiment.replace('   await asyncio.sleep(12)','   await asyncio.sleep(34)',1)
                    if args.slideshow_stability:
                        if '   await asyncio.sleep(12)' not in experiment:raise RuntimeError('Video stability timing fixture mismatch.')
                        experiment=experiment.replace('   await asyncio.sleep(12)','   await asyncio.sleep(25)',1)
                    if args.soak_seconds:
                        experiment=add_soak_recording(experiment,args.soak_seconds,visual_port if args.visual else None)
                if args.vst2_product:
                    old='   await asyncio.sleep(8)'
                    timeline='   await asyncio.sleep(6)\n   product_vst(True)\n   await asyncio.sleep(7)\n   product_vst(False)\n   await asyncio.sleep(7)'
                    if args.vst2_control:timeline=timeline.replace('product_vst(True)','product_vst(False)',1)
                    if old not in experiment:raise RuntimeError('VST timing fixture mismatch.')
                    experiment=experiment.replace(old,timeline,1)
                if args.skip:
                    old="   await asyncio.sleep(8)"
                    new="   await asyncio.sleep(2)\n   import urllib.request\n   with urllib.request.urlopen(f'http://127.0.0.1:{port}/live/status',timeout=5) as response: live_status=json.loads(response.read())\n   if live_status.get('phase')!='sending' or live_status.get('skipped')!=1 or live_status.get('last_skipped_entry_id')!="+repr(skip_ready['entry_id'])+":raise RuntimeError('Live skip status mismatch')\n   await asyncio.sleep(6)"
                    old_good="if l440>300 and r660>300 and l440>4*l660 and r660>4*r440"
                    new_good="if l660>300 and r440>300 and l660>4*l440 and r440>4*r660"
                    if old not in experiment or old_good not in experiment or "'matching_stereo_windows':good," not in experiment:
                        raise RuntimeError('Skip OBS fixture mismatch.')
                    experiment=experiment.replace(old,new,1).replace(old_good,new_good,1).replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'live_status':live_status,",1)
                    if args.restore_skipped:
                        check="  if not good:raise RuntimeError('stereo tones missing from recording')"
                        restored="""  original=[i for i,(l440,l660,r440,r660) in enumerate(windows) if l440>300 and r660>300 and l440>4*l660 and r660>4*r440]
  if not good or not original or min(original)<=max(good):raise RuntimeError('restored track tones missing, out of order or followed by a repeated track')"""
                        if check not in experiment or '   await asyncio.sleep(6)' not in experiment:raise RuntimeError('Restore OBS fixture mismatch.')
                        experiment=experiment.replace('   await asyncio.sleep(6)','   await asyncio.sleep(13)',1).replace(check,restored,1).replace("'matching_stereo_windows':good,", "'matching_stereo_windows':good,'restored_tone_windows':original,",1)
                if args.visual_diagnostic:
                    experiment=add_visual_diagnostic(experiment,visual_port)
                if args.visual and not args.slideshow and not args.visual_recovery and not args.visual_diagnostic and not args.soak_seconds:
                    if args.generated_audio:
                        expected_title=ready.get('live_title')
                        if not isinstance(expected_title,str) or not expected_title or len(expected_title)>200:
                            raise RuntimeError('Invalid synthetic track title.')
                        delay=f"   if live_status.get('phase')!='sending' or live_status.get('entry_id')!={live_entry!r}:raise RuntimeError('Expected generated track is not being sent')"
                    else:
                        delay='   await asyncio.sleep(12)' if args.repeat else '   await asyncio.sleep(8)'
                    after="""
   import urllib.request
   with urllib.request.urlopen('http://127.0.0.1:VISUAL_PORT/api/v1/playback/lease/current',timeout=5) as response: visual_report=json.loads(response.read())
   if not visual_report.get('reported') or not visual_report['reported'].get('title'):raise RuntimeError('Packaged current track missing')
   screenshot=await call('GetSourceScreenshot',{'sourceName':'Synthetic visual','imageFormat':'png','imageWidth':64,'imageHeight':36})
   encoded=base64.b64decode(screenshot['imageData'].split(',',1)[1],validate=True)
   rgba=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','image2pipe','-i','pipe:0','-frames:v','1','-f','rawvideo','-pix_fmt','rgba','pipe:1'],input=encoded,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,check=True).stdout
   title_red=sum(1 for i in range(0,len(rgba),4) if rgba[i]>200 and rgba[i+1]<70 and rgba[i+2]<70 and rgba[i+3]>200)
   if len(rgba)!=64*36*4 or title_red>=visual_red-10:raise RuntimeError('Packaged current track was not visible in OBS')
""".replace('VISUAL_PORT',str(visual_port))
                    if args.generated_audio:
                        after = "\n   await asyncio.sleep(2)" + after
                        after = after.replace("if not visual_report.get('reported') or not visual_report['reported'].get('title'):",
                            f"if not visual_report.get('reported') or visual_report['reported'].get('title')!={expected_title!r}:",1)
                    if delay not in experiment or "'visual_red_pixels':visual_red," not in experiment:raise RuntimeError('Visual title fixture mismatch.')
                    # The non-repeating synthetic tone lasts only six seconds.
                    # Check its title while it is playing, then keep recording
                    # for the same eight seconds used by the original fixture.
                    replacement=delay+after
                    if not args.generated_audio and not args.repeat:
                        replacement='   await asyncio.sleep(3)'+after+'\n   await asyncio.sleep(5)'
                    experiment=experiment.replace(delay,replacement,1).replace("'visual_red_pixels':visual_red,", "'visual_red_pixels':visual_red,'visual_title_red_pixels':title_red,'reported_title':visual_report['reported']['title'],",1)
                revoke_result=[]
                revoke_times=[]
                def revoke_when_playing():
                    try:
                        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        deadline=time.monotonic()+30
                        while time.monotonic()<deadline:
                            with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                status=json.loads(response.read())
                            if status.get('phase')=='sending' and status.get('entry_id') and (not args.revoke_source_skip or status['entry_id']==ready['revoke_first']):
                                time.sleep(2)
                                with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                    confirmed=json.loads(response.read())
                                if confirmed.get('phase')!='sending' or confirmed.get('entry_id')!=status['entry_id']:
                                    raise RuntimeError('Synthetic track stopped before source revocation')
                                process.stdin.write('revoke\n');process.stdin.flush()
                                event=hls.read_event(process,timeout=20)
                                revoke_times.append(time.monotonic())
                                if args.revoke_source_skip:
                                    limit=time.monotonic()+8
                                    while time.monotonic()<limit:
                                        with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                            following=json.loads(response.read())
                                        if following.get('phase')=='sending' and following.get('entry_id')==ready['revoke_second'] and following.get('last_skipped_entry_id')==ready['revoke_first']:
                                            break
                                        time.sleep(.1)
                                    else:raise RuntimeError('Following source not observed after revocation')
                                revoke_result.append(event);return
                            time.sleep(.1)
                        revoke_result.append({'error':'synthetic playback not observed'})
                    except Exception as error:
                        revoke_result.append({'error':str(error)})
                revoke_thread=threading.Thread(target=revoke_when_playing,daemon=True) if args.revoke_source_during_live else None
                if revoke_thread:revoke_thread.start()
                edit_result=[]
                def edit_when_playing():
                    try:
                        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        deadline=time.monotonic()+30
                        while time.monotonic()<deadline:
                            with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                status=json.loads(response.read())
                            if status.get('phase')=='sending' and status.get('entry_id')==ready['edit_first']:
                                process.stdin.write('edit\n');process.stdin.flush()
                                edit_result.append(hls.read_event(process,timeout=20));return
                            time.sleep(.1)
                        edit_result.append({'error':'first synthetic track not observed'})
                    except Exception as error:
                        edit_result.append({'error':str(error)})
                def manual_skip_when_playing():
                    try:
                        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        deadline=time.monotonic()+30
                        while time.monotonic()<deadline:
                            with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                status=json.loads(response.read())
                            if status.get('phase')=='sending' and status.get('entry_id')==ready['manual_first']:
                                time.sleep(args.manual_skip_after)
                                process.stdin.write('manual_skip\n');process.stdin.flush()
                                edit_result.append(hls.read_event(process,timeout=20));return
                            time.sleep(.1)
                        edit_result.append({'error':'first synthetic track not observed'})
                    except Exception as error:
                        edit_result.append({'error':str(error)})
                recovery_result=[]
                def restore_visual_when_observed():
                    try:
                        connection,_=recovery_listener.accept()
                        with connection:
                            connection.settimeout(10)
                            if connection.recv(16)!=b'restore':raise RuntimeError('Unexpected visual recovery signal')
                            process.stdin.write('restore-visual\n');process.stdin.flush()
                            event=hls.read_event(process,timeout=20)
                            if event!={'phase':'visual-restored','content_status':200,'content_matches':True}:raise RuntimeError('Visual restore failed')
                            recovery_result.append(event);connection.sendall(b'restored')
                    except Exception as error:
                        recovery_result.append({'error':str(error)})
                recovery_thread=threading.Thread(target=restore_visual_when_observed,daemon=True) if args.visual_recovery else None
                if recovery_thread:recovery_thread.start()
                vst_result=[]
                def product_vst_commands():
                    try:
                        for expected in ((False,False,False) if args.vst2_control else (False,True,False)):
                            connection,_=recovery_listener.accept()
                            with connection:
                                connection.settimeout(15);payload=b''
                                while not payload.endswith(b'\n') and len(payload)<2048:
                                    part=connection.recv(2048-len(payload))
                                    if not part:break
                                    payload+=part
                                if not payload.endswith(b'\n') or len(payload)>=2048:raise RuntimeError('Invalid VST request framing')
                                request=json.loads(payload)
                                if (not isinstance(request,dict) or set(request)!={'port','password','enabled'}
                                    or type(request['port']) is not int or not 1<=request['port']<=65535
                                    or not isinstance(request['password'],str) or not 1<=len(request['password'])<=200
                                    or request['enabled'] is not expected):raise RuntimeError('Invalid VST request')
                                process.stdin.write(json.dumps(request)+'\n');process.stdin.flush()
                                event=hls.read_event(process,timeout=20)
                                if (event.get('phase')!='vst-toggled' or event.get('enabled') is not expected
                                    or event.get('outcome') not in ('changed','unchanged')):raise RuntimeError('Packaged VST control failed')
                                vst_result.append(event);connection.sendall(b'ok\n')
                    except Exception as error:
                        vst_result.append({'error':str(error)})
                vst_thread=threading.Thread(target=product_vst_commands,daemon=True) if args.vst2_product else None
                if vst_thread:vst_thread.start()
                edit_thread=threading.Thread(target=edit_when_playing if args.edit else manual_skip_when_playing,daemon=True) if args.edit or args.manual_skip else None
                if edit_thread:edit_thread.start()
                restore_result=[]
                def restore_skipped_when_waiting():
                    try:
                        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        deadline=time.monotonic()+30; observed=False
                        while time.monotonic()<deadline:
                            with opener.open(f'http://127.0.0.1:{port}/live/status',timeout=3) as response:
                                status=json.loads(response.read())
                            observed=observed or (status.get('phase')=='sending' and status.get('skipped')==1 and status.get('last_skipped_entry_id')==skip_ready['entry_id'])
                            if observed and status.get('phase')=='waiting':
                                process.stdin.write('restore-skipped\n');process.stdin.flush()
                                restore_result.append(hls.read_event(process,timeout=20));return
                            time.sleep(.1)
                        restore_result.append({'error':'following track did not finish'})
                    except Exception as error:
                        restore_result.append({'error':str(error)})
                restore_thread=threading.Thread(target=restore_skipped_when_waiting,daemon=True) if args.restore_skipped else None
                if restore_thread:restore_thread.start()
                child=subprocess.run([sys.executable,'-c',OBS_CHILD,str(ROOT/'tools/probes'),str(port),network_inode,str(args.soak_seconds),experiment],
                                     stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=max(120,args.soak_seconds+180))
                if restore_thread:
                    restore_thread.join(timeout=5)
                    if restore_thread.is_alive() or restore_result!=[{'phase':'skip-restored','entry_id':skip_ready['entry_id']}]:
                        raise RuntimeError('Skipped track restoration failed: '+str(restore_result))
                if revoke_thread:
                    revoke_thread.join(timeout=5)
                    if revoke_thread.is_alive() or revoke_result!=[{'phase':'revoked','check':'not_ready','segment_status':409}]:
                        raise RuntimeError('Live source revocation failed: '+str(revoke_result))
                if edit_thread:
                    edit_thread.join(timeout=5)
                    expected=[{'phase':'edited','reordered':True,'removed':True}] if args.edit else [{'phase':'manual_skipped','accepted':True,'playlist_unchanged':True}]
                    if edit_thread.is_alive() or edit_result!=expected:
                        raise RuntimeError('Synthetic playlist edit failed: '+str(edit_result))
                if child.returncode:
                    print(child.stderr[-4000:],file=sys.stderr)
                    print(child.stdout[-10000:],file=sys.stderr)
                    raise RuntimeError('Isolated OBS recording failed.')
                if recovery_thread:
                    recovery_thread.join(timeout=5)
                    if recovery_thread.is_alive() or recovery_result!=[{'phase':'visual-restored','content_status':200,'content_matches':True}]:
                        raise RuntimeError('Synthetic visual recovery failed: '+str(recovery_result))
                if vst_thread:
                    vst_thread.join(timeout=5)
                    expected_states=[False,False,False] if args.vst2_control else [False,True,False]
                    if vst_thread.is_alive() or len(vst_result)!=3 or [e.get('enabled') for e in vst_result]!=expected_states:
                        raise RuntimeError('Synthetic VST product control failed: '+str(vst_result))
                obs=json.loads(child.stdout)
                trial=obs.get('obs_smoke',{}).get('integration',{})
                if (obs.get('pass') is not True or obs.get('private_network_verified') is not True or
                    obs.get('host_test_listener_reachable') is not True or trial.get('audio_test_ok') is not True or
                    trial.get('recording_inactive_confirmed') is not True or trial.get('stream_inactive') is not True):raise RuntimeError('OBS evidence incomplete.')
                revoke_audio=None
                if args.revoke_source_control and len([i for i in trial['matching_stereo_windows'] if i>=12])<2:
                    raise RuntimeError('Long-tone control did not continue through the end of recording.')
                if args.revoke_source_during_live:
                    if trial.get('time_namespace')!=os.stat('/proc/self/ns/time').st_ino or len(revoke_times)!=1:
                        raise RuntimeError('Source revocation clock cannot be aligned.')
                    offset=revoke_times[0]-trial['recording_start_monotonic']
                    windows=trial['frequency_windows']
                    before=[i for i in trial['matching_stereo_windows'] if (i+1)*.5<=offset]
                    after=[i for i in range(len(windows)) if i*.5>=offset+2]
                    if args.revoke_source_skip:
                        following=[i for i in trial['following_swapped_windows'] if i*.5>=offset]
                        if not before or not following:raise RuntimeError('Expected recorded source transition not observed.')
                        revoke_audio={'completion_seconds_after_record_start':round(offset,3),'matching_windows_before':before,
                                      'following_source_windows':following,'window_seconds':0.5}
                    else:
                        if not before or len(after)<2 or any(max(windows[i])>=300 for i in after):
                            raise RuntimeError('Expected recorded tone before revocation and later silence not observed.')
                        revoke_audio={'completion_seconds_after_record_start':round(offset,3),'matching_windows_before':before,
                                      'quiet_windows_at_least_two_seconds_later':after,'window_seconds':0.5}
                transport_report=None
                if transport_relay:
                    transport_relay.finish()
                    if (trial.get('record_time_namespace')!=os.readlink('/proc/self/ns/time') or
                        type(trial.get('record_request_ns')) is not int or type(trial.get('record_confirmed_ns')) is not int or
                        not 0<=trial['record_confirmed_ns']-trial['record_request_ns']<5_000_000_000):
                        raise RuntimeError('Recording clock cannot be aligned safely.')
                    command=['flatpak','run','--user','--branch=prototype',*common,'--filesystem='+str(root)+':ro',
                             '--command=ffprobe',hls.APP,'-v','error','-select_streams','a:0','-show_packets',
                             '-show_entries','packet=pts_time,duration_time,pos','-of','json',str(transport_relay.capture)]
                    analyzed=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,check=True)
                    if len(analyzed.stdout)>4*1024*1024:raise RuntimeError('Unexpected probe output size.')
                    packets=json.loads(analyzed.stdout).get('packets')
                    if not isinstance(packets,list):raise RuntimeError('Packet timing unavailable.')
                    transport_report=ts_timing_observer.summarize_packets(packets,transport_relay.chunks,trial['record_confirmed_ns'])
                    transport_report.update({'record_confirmation_delay_ms':round((trial['record_confirmed_ns']-trial['record_request_ns'])/1e6,3),
                                             'recording_clock_namespace_matches':True,'relay_forwarded_bytes':transport_relay.sent_bytes,
                                             'ffprobe_source':'packaged Flatpak runtime'})
                if args.shared_test_parent:
                    deadline=time.monotonic()+180
                    while not (args.shared_test_parent/'ace-complete').is_file():
                        if (args.shared_test_parent/'ace-error.txt').exists() or time.monotonic()>deadline:
                            raise RuntimeError('Synthetic ACE job was not completed.')
                        time.sleep(.1)
                if args.revoke_source_during_live:
                    revoked=revoke_result[0]
                else:
                    process.stdin.write('revoke\n');process.stdin.flush()
                    revoked=hls.read_event(process)
                if revoked!={'phase':'revoked','check':'not_ready','segment_status':409}:raise RuntimeError('Revocation failed.')
                process.stdin.write('stop\n');process.stdin.flush()
                if hls.read_event(process)!={'phase':'stopped','listener_closed':True} or process.wait(timeout=30)!=0:raise RuntimeError('Bridge did not stop.')
                passed = (obs.get('obs_smoke',{}).get('obs_exit_code') == 0 and
                          (not args.soak_seconds or trial.get('soak',{}).get('within_test_threshold') is True))
                print(json.dumps({'ok':passed,'bundle_sha256':args.expected_sha256,'private_loopback_only':True,'host_guard_unreachable':True,
                    'actual_obs_started':True,'obs_separate_sandbox':True,'newsrs_packaged_flatpak':True,'synthetic_data':True,'audio_mode':'live' if args.live_audio else 'hls','repeat_test':args.repeat,'skip_test':args.skip,'manual_skip_test':args.manual_skip,'playlist_edit_test':args.edit,'reconnect_test':args.reconnect,
                    'packaged_visual_test':args.visual,
                    'visual_diagnostic':args.visual_diagnostic,
                    'slideshow_test':args.slideshow,
                    'slideshow_stability_test':args.slideshow_stability,
                    'overlay_stability_test':args.overlay_stability,
                    'visual_recovery_test':args.visual_recovery,
                    'synthetic_visual_restored':bool(recovery_result) if args.visual_recovery else None,
                    'vst2_product_test':args.vst2_product,
                    'vst2_control_test':args.vst2_control,
                    'vst2_diagnostic_test':args.vst2_diagnostic,
                    'tone_long_test':args.tone_long,
                    'transport_observation':transport_report,
                    'vst2_product_toggles':vst_result if args.vst2_product else None,
                    'generated_audio_reference_sha256':reference_digest if args.generated_audio else None,
                    'generated_audio_reference_read_only':ready.get('reference_read_only_confirmed') if args.generated_audio and not args.record_new_generated else None,
                    'new_generated_track_from_shared_dataset':args.record_new_generated,
                    'full_track_test':args.full_track,
                    'soak_seconds':args.soak_seconds,
                    'user_installation_changed':False,'runtime_choice_status':ready['runtime_choice_status'],
                    'ffmpeg_version':ready['ffmpeg_version'],'segment_sha256':ready['segment_sha256'],
                    'source_revocation_refused':True,'listener_closed':True,
                    'source_revoked_during_live':args.revoke_source_during_live,
                    'source_revocation_skip':args.revoke_source_skip,
                    'source_revocation_control':args.revoke_source_control,
                    'restored_skipped_test':args.restore_skipped,
                    'source_revocation_recording':revoke_audio,
                    'obs_exited_cleanly':obs.get('obs_smoke',{}).get('obs_exit_code')==0,'obs':obs},ensure_ascii=False,indent=2))
                if not passed:return 1
            except Exception:
                errors.seek(0);detail=errors.read()[-3000:]
                if detail:print(detail,file=sys.stderr)
                raise
            finally:
                if recovery_listener:recovery_listener.close()
                if transport_relay:transport_relay.close()
                hls.stop(process)
    return 0


def main():
    args=arguments()
    if args.inner:return inner(args)
    with socket.socket() as guard:
        guard.bind(('127.0.0.1',0));guard.listen(1)
        command=['unshare','--user','--map-root-user','--net',sys.executable,str(Path(__file__).resolve()),
                 '--inner','--guard-port',str(guard.getsockname()[1]),'--parent-net',str(os.stat('/proc/self/ns/net').st_ino),'--bundle',str(args.bundle),
                 '--expected-sha256',args.expected_sha256,'--run-synthetic-recording']
        if args.control_audio:command.append('--control-audio')
        if args.live_audio:command.append('--live-audio')
        if args.repeat:command.append('--repeat')
        if args.soak_seconds:command.extend(['--soak-seconds',str(args.soak_seconds)])
        if args.skip:command.append('--skip')
        if args.restore_skipped:command.append('--restore-skipped')
        if args.manual_skip:command.append('--manual-skip')
        if args.revoke_source_during_live:command.append('--revoke-source-during-live')
        if args.revoke_source_skip:command.append('--revoke-source-skip')
        if args.revoke_source_control:command.append('--revoke-source-control')
        if args.manual_skip_after != 2:command.extend(['--manual-skip-after',str(args.manual_skip_after)])
        if args.reconnect:command.append('--reconnect')
        if args.edit:command.append('--edit')
        if args.visual:command.append('--visual')
        if args.visual_diagnostic:command.append('--visual-diagnostic')
        if args.slideshow:command.append('--slideshow')
        if args.slideshow_stability:command.append('--slideshow-stability')
        if args.overlay_stability:command.append('--overlay-stability')
        if args.visual_recovery:command.append('--visual-recovery')
        if args.vst2_product:command.append('--vst2-product')
        if args.vst2_control:command.append('--vst2-control')
        if args.vst2_diagnostic:command.append('--vst2-diagnostic')
        if args.tone_long:command.append('--tone-long')
        if args.observe_transport:command.append('--observe-transport')
        if args.generated_audio:command.extend(['--generated-audio',str(args.generated_audio),'--expected-audio-sha256',args.expected_audio_sha256])
        if args.full_track:command.append('--full-track')
        if args.shared_test_parent:command.extend(['--shared-test-parent',str(args.shared_test_parent),'--synthetic-acestep-root',str(args.synthetic_acestep_root)])
        if args.record_new_generated:command.append('--record-new-generated')
        return subprocess.run(command,stdin=subprocess.DEVNULL,timeout=max(180,args.soak_seconds+240)).returncode

if __name__=='__main__':
    raise SystemExit(main())
