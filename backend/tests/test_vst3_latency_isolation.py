"""The actual isolated child protocol must align an explicitly delayed signal."""
from pathlib import Path
import struct
import sys
import time
import wave

import pytest

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, isolation_negative_control, scan_vst3_parameters
from newsrs.vst3_render import render_wav


@pytest.fixture
def synthetic_host(tmp_path):
    if sys.platform != 'linux' or not Path('/usr/bin/bwrap').is_file():
        pytest.skip('Linux bubblewrap is unavailable')
    host = tmp_path / 'host'
    host.write_text('''#!/usr/bin/python3
import os, struct

def exact(n):
 data = b''
 while len(data) < n:
  part = os.read(0, n-len(data))
  if not part: raise SystemExit(1)
  data += part
 return data

latency = 513
os.write(1, b'NRSV3\\x02\\x00\\x00' + struct.pack('<I', latency))
queue = bytes(latency * 8)
while True:
 count = struct.unpack('<I', exact(4))[0]
 if not count: break
 samples = exact(count * 8)
 data = queue + samples
 os.write(1, struct.pack('<I', count) + data[:count * 8])
 queue = data[count * 8:]
''')
    host.chmod(0o700)
    plugin = tmp_path / 'fixture.vst3'
    plugin.write_bytes(b'not a real plugin; synthetic child only')
    if not isolation_negative_control(host, plugin, '0' * 32):
        pytest.skip('Required Linux isolation is unavailable')
    return host, plugin


def test_delayed_child_is_compensated_through_real_isolation(synthetic_host, tmp_path):
    host, plugin = synthetic_host
    source, result = tmp_path / 'source.wav', tmp_path / 'result.wav'
    samples = [v for i in range(1301) for v in (i - 650, 650 - i)]
    audio = struct.pack('<' + 'h' * len(samples), *samples)
    with wave.open(str(source), 'wb') as out:
        out.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        out.writeframes(audio)
    info = render_wav(source, result, host=host, plugin=plugin, class_id='0' * 32)
    with wave.open(str(result), 'rb') as out:
        assert out.getnframes() == 1301 and out.readframes(1301) == audio
    assert info['latency_samples'] == 513 and info['latency_compensated'] is True


def test_old_host_protocol_is_refused(synthetic_host):
    host, plugin = synthetic_host
    host.write_text("#!/usr/bin/python3\nimport os\nos.write(1,b'NRSV3\\x01\\x00\\x00')\n")
    with pytest.raises(Vst3Error, match='starší verzi|starší verze'):
        IsolatedVst3Process(host, plugin, '0' * 32)


@pytest.mark.parametrize('parameters', [[], [{'id': 7, 'value': 0.5}]])
def test_realtime_protocol_selects_mode_and_transfers_stereo(synthetic_host, parameters):
    host, plugin = synthetic_host
    host.write_text('''#!/usr/bin/python3
import os,struct,sys
def exact(n):
 b=b''
 while len(b)<n:
  part=os.read(0,n-len(b))
  if not part: raise SystemExit(1)
  b+=part
 return b
mode=sys.argv[2]
configured=mode.startswith('--realtime-configured=')
if not configured and not mode.startswith('--realtime='): raise SystemExit(2)
os.write(1,b'NRSV3'+bytes([5 if configured else 4,0,0])+struct.pack('<I',0))
if configured:
 n=struct.unpack('<I',exact(4))[0]
 exact(12*n); os.write(1,struct.pack('<I',n))
while True:
 n=struct.unpack('<I',exact(4))[0]
 if not n: break
 samples=struct.unpack('<'+'f'*(2*n),exact(8*n))
 os.write(1,struct.pack('<I',n)+struct.pack('<'+'f'*(2*n),*(v*.5 for v in samples)))
''')
    samples = struct.pack('<ffff', 0.75, -0.5, 0.25, -0.125)
    with IsolatedVst3Process(host, plugin, '0' * 32, realtime=True, parameters=parameters) as effect:
        assert struct.unpack('<ffff', effect.process_block(samples)) == (0.375, -0.25, 0.125, -0.0625)


def test_realtime_refuses_offline_host_and_out_of_range_timeout(synthetic_host):
    host, plugin = synthetic_host
    with pytest.raises(Vst3Error, match='starší verzi|starší verze'):
        IsolatedVst3Process(host, plugin, '0' * 32, realtime=True)
    with pytest.raises(Vst3Error, match='časový limit'):
        IsolatedVst3Process(host, plugin, '0' * 32, realtime=True, block_timeout=1.1)


def test_realtime_timeout_covers_complete_block_and_reaps_child(synthetic_host):
    host, plugin = synthetic_host
    host.write_text('''#!/usr/bin/python3
import os,struct,time
os.write(1,b'NRSV3\\x04\\x00\\x00'+struct.pack('<I',0))
os.read(0,4100)
time.sleep(.04)
os.write(1,struct.pack('<I',512))
time.sleep(.2)
os.write(1,bytes(4096))
''')
    with IsolatedVst3Process(host, plugin, '0' * 32, realtime=True, block_timeout=.07) as effect:
        child = effect.process
        start = time.monotonic()
        with pytest.raises(Vst3Error, match='časovém limitu'):
            effect.process_block(bytes(4096))
        assert time.monotonic() - start < .8
        assert effect.process is None
        child.wait(timeout=5)


def test_excessive_reported_latency_is_refused(synthetic_host):
    host, plugin = synthetic_host
    host.write_text("#!/usr/bin/python3\nimport os,struct\nos.write(1,b'NRSV3\\x02\\x00\\x00'+struct.pack('<I',480001))\n")
    with pytest.raises(Vst3Error, match='latence'):
        IsolatedVst3Process(host, plugin, '0' * 32)


def test_reported_latency_change_is_explained_without_publishing_output(synthetic_host):
    host, plugin = synthetic_host
    host.write_text("#!/usr/bin/python3\nimport os,struct\nos.write(1,b'NRSV3\\x02\\x00\\x00'+struct.pack('<I',0))\nos.read(0,4100)\nraise SystemExit(23)\n")
    with IsolatedVst3Process(host, plugin, '0' * 32) as process:
        with pytest.raises(Vst3Error, match='změnil hlášenou latenci'):
            process.process_block(bytes(4096))


def test_parameter_limit_explains_need_for_compatible_host(synthetic_host):
    host, plugin = synthetic_host
    host.write_text('#!/usr/bin/python3\nraise SystemExit(25)\n')
    with pytest.raises(Vst3Error, match='počet parametrů.*limit hostitele'):
        scan_vst3_parameters(host, plugin, '0' * 32)


def test_parameter_scan_accepts_limit_and_rejects_one_more(synthetic_host):
    host, plugin = synthetic_host
    host.write_text('''#!/usr/bin/python3
import os,struct
os.write(1,b'NRSV3P\\x01\\x00'+struct.pack('<I',1024))
for i in range(1024):
 os.write(1,struct.pack('<Iiidd',i,0,1,.5,.5)+struct.pack('<I',1)+b'P'+struct.pack('<I',0))
''')
    values = scan_vst3_parameters(host, plugin, '0' * 32)
    assert len(values) == 1024 and values[0]['id'] == 0 and values[-1]['id'] == 1023
    host.write_text("#!/usr/bin/python3\nimport os,struct\nos.write(1,b'NRSV3P\\x01\\x00'+struct.pack('<I',1025))\n")
    with pytest.raises(Vst3Error, match='příliš mnoho parametrů'):
        scan_vst3_parameters(host, plugin, '0' * 32)
