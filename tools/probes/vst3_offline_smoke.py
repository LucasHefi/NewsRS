#!/usr/bin/env python3
"""Opt-in isolated VST3 host/WAV test using only generated synthetic audio."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import select
import struct
import tempfile
import time
import wave

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, isolation_negative_control
from newsrs.vst3_render import RenderError, render_wav


def digest(path):
    sha=hashlib.sha256()
    with path.open('rb') as file:
        while chunk:=file.read(1024*1024):sha.update(chunk)
    return sha.hexdigest()


def owned_child_pidfds(process):
    """Keep handles only to children of the process created by this probe."""
    found=set()
    pending=[process.pid]
    while pending:
        pid=pending.pop()
        try:children=(Path('/proc')/str(pid)/'task'/str(pid)/'children').read_text().split()
        except OSError:continue
        for value in children:
            child=int(value)
            if child not in found:
                found.add(child);pending.append(child)
    handles=[]
    for pid in found:
        try:handles.append(os.pidfd_open(pid))
        except ProcessLookupError:pass
    if not handles:raise RuntimeError('No owned VST3 child processes were observed.')
    return handles


def confirm_exited(handles):
    try:
        deadline=time.monotonic()+5
        pending=set(handles)
        while pending and time.monotonic()<deadline:
            readable,_,_=select.select(list(pending),[],[],max(0,deadline-time.monotonic()))
            pending.difference_update(readable)
        if pending:raise RuntimeError('An owned isolated VST3 child remained running.')
    finally:
        for handle in handles:os.close(handle)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-vst3',action='store_true')
    parser.add_argument('--host',required=True,type=Path)
    parser.add_argument('--host-sha256',required=True)
    parser.add_argument('--plugin',required=True,type=Path)
    parser.add_argument('--plugin-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_vst3:parser.error('Explicit --run-synthetic-vst3 is required.')
    host=args.host.resolve(strict=True);plugin=args.plugin.resolve(strict=True)
    binary=plugin/'Contents/x86_64-linux'/f'{plugin.stem}.so'
    if digest(host)!=args.host_sha256 or digest(binary)!=args.plugin_sha256:
        parser.error('Host or test plugin hash does not match.')
    class_id='647370206B31732020202020756E7363'
    if not isolation_negative_control(host,plugin,class_id):raise RuntimeError('Isolation negative controls failed.')
    # Incorrect class must fail closed, without producing output.
    try:
        with IsolatedVst3Process(host,plugin,'647370206B31732020202020756E7362'):
            raise AssertionError('Unknown class was accepted')
    except Vst3Error:
        pass
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-render-smoke-') as directory:
        root=Path(directory);source=root/'input.wav';target=root/'output.wav'
        frames=48000*3
        pcm=bytearray()
        for n in range(frames):
            pcm.extend(struct.pack('<hh',round(.7*32767*math.sin(2*math.pi*440*n/48000)),
                                     round(.7*32767*math.sin(2*math.pi*660*n/48000))))
        with wave.open(str(source),'wb') as file:
            file.setparams((2,2,48000,0,'NONE','not compressed'));file.writeframes(pcm)
        before=digest(source)
        invalid_target=root/'invalid.wav'
        try:
            render_wav(source,invalid_target,host=host,plugin=plugin,
                       class_id='647370206B31732020202020756E7362')
        except RenderError:
            pass
        else:
            raise AssertionError('Invalid class produced a WAV')
        if invalid_target.exists() or list(root.glob('.newsrs-vst3-*')):
            raise AssertionError('Failed render left a result or partial file')
        result=render_wav(source,target,host=host,plugin=plugin,class_id=class_id)
        if digest(source)!=before or result['frames']!=frames or result['input_pcm_sha256']==result['output_pcm_sha256']:
            raise RuntimeError('Output did not preserve the source or modify the test audio.')
        with wave.open(str(target),'rb') as file:
            if (file.getnchannels(),file.getsampwidth(),file.getframerate(),file.getnframes())!=(2,2,48000,frames):
                raise RuntimeError('Unexpected WAV format.')
            raw=file.readframes(frames)
        values=struct.unpack('<'+'h'*(len(raw)//2),raw)
        # Inspect only a settled second. Each channel should retain its own tone.
        sums=[[0.0,0.0],[0.0,0.0]]
        for n in range(48000,96000):
            for channel in (0,1):
                for frequency_index,frequency in enumerate((440,660)):
                    sums[channel][frequency_index]+=values[n*2+channel]*math.sin(2*math.pi*frequency*n/48000)
        ratios=[abs(sums[0][0])/(abs(sums[0][1])+1),abs(sums[1][1])/(abs(sums[1][0])+1)]
        if min(ratios)<10:raise RuntimeError('Stereo channel frequencies did not survive.')
        # Fail a separately owned child and ensure the parent survives.
        child=IsolatedVst3Process(host,plugin,class_id)
        try:
            child.process_block(struct.pack('<ff',float('nan'),0))
        except Vst3Error:
            pass
        else:
            raise AssertionError('Non-finite input was accepted')
        crash_handles=owned_child_pidfds(child.process)
        process=child.process;process.kill();process.wait(timeout=5)
        try:
            try:child.process_block(struct.pack('<ff',.1,.2))
            except Vst3Error:pass
            else:raise AssertionError('Killed child was accepted')
        finally:child.close(graceful=False)
        confirm_exited(crash_handles)
        # Synthetic host that never responds to a block tests the bounded timeout.
        fake=root/'stall-host'
        fake.write_text('#!/usr/bin/python3\nimport os,time\nos.write(1,b"NRSV3\\x02\\x00\\x00"+bytes(4))\nos.read(0,4096)\ntime.sleep(30)\n')
        fake.chmod(0o700)
        with IsolatedVst3Process(fake,plugin,class_id,block_timeout=.5) as stalled:
            stall_handles=owned_child_pidfds(stalled.process)
            try:stalled.process_block(struct.pack('<ff',.1,.2))
            except Vst3Error:pass
            else:raise AssertionError('Stalled child was accepted')
        confirm_exited(stall_handles)
        print(json.dumps({'ok':True,'negative_file_and_network_controls':True,'wrong_class_rejected':True,
            'source_unchanged':True,'different_output':True,'stereo_frequency_ratios':[round(x,2) for x in ratios],
            'owned_crash_contained':True,'stalled_child_stopped':True,'owned_descendants_exited':True,
            'nonfinite_input_rejected':True,'failed_render_no_result_or_partial':True,'render':result,
            'host_sha256':args.host_sha256,'plugin_binary_sha256':args.plugin_sha256,
            'system_configuration_changed':False},indent=2))


if __name__=='__main__':main()
