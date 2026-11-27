"""Probe PCM transport only inside a disposable, hardware-free PipeWire session."""
import os, sys, time, wave, struct, math, tempfile
from pathlib import Path
from threading import Thread
from uuid import uuid4
sys.path.insert(0, 'backend')
from newsrs.linux_pulse import Connection
from newsrs.linux_audio_output import _save_selection
from newsrs.linux_playlist_output import TrackRun, StartRequest
runtime=Path(os.environ['XDG_RUNTIME_DIR']).resolve()
config=Path(os.environ['XDG_CONFIG_HOME']).resolve()
temporary=Path(tempfile.gettempdir()).resolve()
if not runtime.is_relative_to(temporary) or not config.is_relative_to(temporary):
    raise SystemExit('A disposable runtime and configuration directory under /tmp are required.')
with Connection(runtime/'pulse/native') as connection:
    print('server', connection.server(), flush=True)
    print('before', [s.name for s in connection.sinks()], flush=True)
    assert all(s.name == 'auto_null' and not s.hardware for s in connection.sinks()), 'Private server must not discover hardware'
    module=connection.load_null_sink(b'sink_name=newsrs_test rate=48000 channels=2 channel_map=front-left,front-right')
    _save_selection('newsrs_test')
    with tempfile.TemporaryFile() as f:
        with wave.open(f,'wb') as out:
            out.setparams((2,2,48000,48000*12,'NONE','not compressed'))
            out.writeframes(b''.join(struct.pack('<hh',*(int(3000*math.sin(2*math.pi*440*i/48000)),)*2) for i in range(48000*12)))
        f.seek(0)
        audio=wave.open(f,'rb')
        spec=StartRequest(token='a'*43,run_id=str(uuid4()),entry_id=str(uuid4()),device='newsrs_test',position=2)
        run=TrackRun(spec,Path('/tmp/unused'))
        errors=[]
        def play():
            try: run._send(audio, 48000*12*4, lambda: None)
            except Exception as exc: errors.append((type(exc).__name__,str(exc)))
        t=Thread(target=play); t.start()
        deadline=time.monotonic()+5
        while run.state()['phase']!='playing' and t.is_alive() and time.monotonic()<deadline: time.sleep(.05)
        assert run.state()['phase']=='playing', (run.state(), errors)
        time.sleep(.8)
        print('playing',run.state(),flush=True)
        assert run.state()['position'] >= 2
        run.cancel.set(); t.join(4); assert not t.is_alive(), 'cancel timed out'
        print('paused',run.state(), 'errors',errors,flush=True)
        assert not errors
        audio.close(); f.seek(0); audio=wave.open(f,'rb')
        run=TrackRun(spec.model_copy(update={'position':6,'run_id':str(uuid4())}),Path('/tmp/unused'))
        t=Thread(target=play); t.start()
        deadline=time.monotonic()+5
        while run.state()['phase']!='playing' and t.is_alive() and time.monotonic()<deadline: time.sleep(.05)
        assert run.state()['phase']=='playing', (run.state(),errors)
        time.sleep(.4); print('resumed after seek',run.state(),flush=True)
        connection.unload_module(module)
        t.join(5)
        print('removed sink',run.state(),'errors',errors,'thread_alive',t.is_alive(),flush=True)
        if t.is_alive(): run.cancel.set(); t.join(4)
        assert not t.is_alive() and errors and errors[0][0] in ('PulseError','PulseUnavailable')
