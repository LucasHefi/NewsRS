#!/usr/bin/env python3
"""Exercise an extracted desktop window using synthetic audio and private PipeWire."""
import argparse
import ctypes
import json
import math
import os
from array import array
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-private-audio', action='store_true')
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inspect-spectrum', action='store_true')
    args = parser.parse_args()
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '/')).resolve()
    config = Path(os.environ.get('XDG_CONFIG_HOME', '/')).resolve()
    temporary = Path(tempfile.gettempdir()).resolve()
    package = args.package_root.resolve(strict=True)
    if (not args.run_private_audio or not runtime.is_relative_to(temporary) or not config.is_relative_to(temporary)
            or not package.is_relative_to(temporary) or not os.environ.get('DISPLAY')
            or os.environ.get('WAYLAND_DISPLAY') or os.environ.get('PULSE_SERVER') != f'unix:{runtime}/pulse/native'):
        parser.error('Expected an isolated X display, temporary profile and private Pulse socket')
    output = args.output.resolve()
    if not output.is_relative_to(temporary) or output.exists(): parser.error('Expected a new temporary output directory')
    output.mkdir(mode=0o700)
    data = Path(tempfile.mkdtemp(prefix='newsrs-remaining-'))
    env = dict(os.environ, NEWSRS_TEST_WEB_ROOT=str(package/'usr/share/newsrs-desktop/web'),
               NEWSRS_TEST_BACKEND_ROOT=str(package/'usr/lib/newsrs-desktop/python'), NEWSRS_TEST_AUDIO_FORMAT='flac')
    services=[]; server=window=recorder=None
    try:
        for command in (['pipewire'], ['wireplumber','-p','policy'], ['pipewire-pulse']):
            services.append(subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
        socket = runtime/'pulse/native'
        for _ in range(200):
            if socket.exists(): break
            if any(process.poll() is not None for process in services): raise RuntimeError('Private audio service stopped')
            time.sleep(.05)
        else: raise RuntimeError('Private Pulse socket unavailable')
        sys.path.insert(0,str(package/'usr/lib/newsrs-desktop/python'))
        from newsrs.linux_pulse import Connection
        with Connection(socket) as pulse:
            sinks=pulse.sinks()
            if 'PipeWire' not in pulse.server()[0] or not sinks or any(sink.hardware or sink.name!='auto_null' for sink in sinks):
                raise RuntimeError('Private server has unexpected outputs')
        server=subprocess.Popen([str(ROOT/'.venv/bin/python'),str(ROOT/'tools/probes/playlist_load_server.py'),
            '--disposable-test-data',str(data)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        config_json=json.loads(server.stdout.readline())
        window=subprocess.Popen([str(package/'usr/lib/newsrs-desktop/newsrs-window'),config_json['url']],env=env,
                                stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(150):
            tree=subprocess.check_output(['xwininfo','-root','-tree'],env=env,text=True)
            if 'NewsRS 0.1.1' in tree: break
            if window.poll() is not None: raise RuntimeError('Native window exited')
            time.sleep(.1)
        else: raise RuntimeError('Native window unavailable')
        time.sleep(3)
        raw=output/'audio.raw'
        recorder=subprocess.Popen(['pw-record','--raw','--rate=48000','--channels=2','--format=s16','--target=auto_null',
            '--properties={ stream.capture.sink = true }',str(raw)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(1)
        x=ctypes.CDLL('libX11.so.6'); t=ctypes.CDLL('libXtst.so.6'); x.XOpenDisplay.restype=ctypes.c_void_p
        x.XFlush.argtypes=[ctypes.c_void_p]; t.XTestFakeMotionEvent.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_ulong]
        t.XTestFakeButtonEvent.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_int,ctypes.c_ulong]
        display=x.XOpenDisplay(None)
        if not display: raise RuntimeError('Private X display unavailable')
        def click(xpos,ypos):
            t.XTestFakeMotionEvent(display,-1,xpos,ypos,0);t.XTestFakeButtonEvent(display,1,1,0);t.XTestFakeButtonEvent(display,1,0,0);x.XFlush(display)
        click(450,806);time.sleep(5);click(735,806);time.sleep(3)
        from PIL import ImageGrab
        ImageGrab.grab().save(output/'after-seek.png')
        if args.inspect_spectrum:
            click(1040,806);time.sleep(1)
            ImageGrab.grab().save(output/'spectrum-controls.png')
            click(160,575);time.sleep(2)
            ImageGrab.grab().save(output/'spectrum-enabled.png')
            click(460,502);time.sleep(1)
            ImageGrab.grab().save(output/'spectrum-paused.png')
        recorder.terminate();recorder.wait(timeout=5)
        values=array('h');values.frombytes(raw.read_bytes())
        if sys.byteorder!='little': values.byteswap()
        seconds=[]
        for start in range(0,len(values)-96000+1,96000):
            block=values[start:start+96000]
            seconds.append(round(math.sqrt(sum(value*value for value in block)/len(block)),1))
        if sum(level>100 for level in seconds)<4: raise RuntimeError('Synthetic signal not captured: '+str(seconds))
        print(json.dumps({'ok':True,'private_pipewire':True,'hardware_outputs':0,'seconds_rms':seconds,
                          'package_root':str(package),'screenshot':str(output/'after-seek.png')}))
    finally:
        for process in (recorder,window,server,*reversed(services)):
            if process and process.poll() is None:
                process.terminate()
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired: process.kill();process.wait()
        shutil.rmtree(data,ignore_errors=True)

if __name__=='__main__': main()
