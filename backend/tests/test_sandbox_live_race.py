"""Concurrent removals during exact live-stream validation windows."""
import io
import subprocess
import sys
import threading
import wave

import pytest

from newsrs import sandbox_hls_bridge as bridge
import sandbox_live_audio as live


def test_pipe_reader_handles_timeout_data_and_eof():
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import sys,time; time.sleep(.2); sys.stdout.buffer.write(b'abc'); sys.stdout.flush()"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    reader = live.WindowsPipeReader(process.stdout)
    try:
        assert reader.read(.01) is None
        assert reader.read(5) == b'abc'
        assert reader.read(5) == b''
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None: process.kill(); process.wait(timeout=5)
        process.stdout.close(); reader.close()


def test_feed_pacer_absorbs_short_transition_without_unbounded_burst():
    pacer = live.FeedPacer(0.0)
    now = 0.0
    for _ in range(10):
        now += pacer.after_write(4800, now)
    # After waiting, the chunk deadlines target 300 ms ahead of the clock.
    assert now == pytest.approx(0.7)

    now += 0.25  # Simulate a slow playlist transition.
    pacer.start_track(now)
    caught_up = now
    for _ in range(3):
        caught_up += pacer.after_write(4800, caught_up)
    assert caught_up - now == pytest.approx(0.05)

    now = caught_up + 10  # A long pause must not produce an unlimited burst.
    pacer.start_track(now)
    after_audio = now
    for _ in range(10):
        after_audio += pacer.after_write(4800, after_audio)
    assert after_audio - now == pytest.approx(0.7)


def pcm_wav(value):
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(bytes([value, 0, value, 0]) * 48000)
    return output.getvalue()


@pytest.mark.parametrize('delete_during_first_head', [True, False])
@pytest.mark.parametrize('status', [404, 409])
def test_current_removal_between_snapshot_and_audio_check_continues(tmp_path, monkeypatch, delete_during_first_head, status):
    encoder = tmp_path / 'passthrough'
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b:break\n os.write(1,b)\n')
    encoder.chmod(0o700)
    monkeypatch.setattr(live, 'CHECK_SECONDS', .05)
    first = ('a', 48000, 0, True); second = ('b', 48000, 48000, True)
    state = {'removed': False, 'checks': 0}
    wav = {'a': pcm_wav(1), 'b': pcm_wav(2)}

    class Server:
        ffmpeg = encoder
        stopping = threading.Event()
        phases = []
        checkpoints = []
        def update_live(self, _token, phase, *_args, **_kw): self.phases.append(phase)
        def consume_skip(self, _token): return False
        def checkpoint_live(self, _token, revision, entries, consumed, deferred, played_any, interrupted):
            self.checkpoints.append((revision, tuple(entries), frozenset(consumed), interrupted))

    server = Server()
    class Writer:
        chunks = bytearray()
        def write(self, data):
            self.chunks.extend(data)
            if b'\2\0\2\0' in self.chunks: server.stopping.set()
        def flush(self): pass

    class Handler:
        wfile = Writer()
        close_connection = False
        def send_response_only(self, _status): pass
        def send_header(self, _key, _value): pass
        def end_headers(self): pass

    handler = Handler(); handler.server = server
    def snapshot(_server, **_kwargs):
        return (2, (('b', 48000, 0, True),)) if state['removed'] else (1, (first, second))
    def audio(_server, identifier, _frames, *, head=False):
        if identifier == 'a' and head:
            state['checks'] += 1
            if state['checks'] == (1 if delete_during_first_head else 2):
                state['removed'] = True
                raise bridge.BridgeError(status)
        return (b'' if head else wav[identifier], 'etag-' + identifier, len(wav[identifier]))

    thread = threading.Thread(target=live.stream_live, args=(handler, (1, (first, second)), snapshot, audio,
        bridge.live_playlist_compatible, lambda _server: (False, False), 'token', bridge.BridgeError, None))
    thread.start(); thread.join(timeout=8)
    if thread.is_alive():
        server.stopping.set(); thread.join(timeout=4)
        pytest.fail('live stream did not advance to the remaining item')
    assert state['removed'] and b'\2\0\2\0' in handler.wfile.chunks
    assert any(revision == 2 and entries[0][0] == 'b' for revision, entries, _, _ in server.checkpoints)
    assert 'failed' not in server.phases
    if delete_during_first_head:
        assert b'\1\0\1\0' not in handler.wfile.chunks
