"""The actual isolated child protocol must align an explicitly delayed signal."""
from pathlib import Path
import struct
import sys
import wave

import pytest

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, isolation_negative_control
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


def test_excessive_reported_latency_is_refused(synthetic_host):
    host, plugin = synthetic_host
    host.write_text("#!/usr/bin/python3\nimport os,struct\nos.write(1,b'NRSV3\\x02\\x00\\x00'+struct.pack('<I',480001))\n")
    with pytest.raises(Vst3Error, match='latence'):
        IsolatedVst3Process(host, plugin, '0' * 32)
