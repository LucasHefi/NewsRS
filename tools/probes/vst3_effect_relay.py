"""Disposable synthetic AAC -> isolated VST3 -> AAC relay for OBS probing.

Only a private loopback network may be used by the caller. This instrument is
not an application feature and is not a general-purpose audio proxy.
"""
from contextlib import ExitStack
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import threading
import time

from ts_timing_observer import LoopbackRelay
from newsrs.vst3_live_pcm import Vst3LivePCM
from newsrs.vst3_snapshot import stage_vst3

CLASS_ID = '647370206B31732020202020756E7363'
GAIN = 536350147
CHUNK = 4800 * 4


class EffectRelay(LoopbackRelay):
    def __init__(self, port, capture, *, host, plugin, ffmpeg_prefix, enabled):
        super().__init__(port, capture)
        self.host, self.plugin = Path(host), Path(plugin)
        self.ffmpeg_prefix = list(ffmpeg_prefix)
        self.enabled = enabled
        self.stats = {'enabled': enabled, 'chunks': 0, 'frames': 0, 'clipped_samples': 0,
                      'input_energy': 0, 'output_energy': 0, 'longest_chunk_ms': 0.0}
        self.child_error = None
        self.stop_requested = threading.Event()
        self.children_lock = threading.Lock()
        self.decoder = self.encoder = None
        self.snapshot_directory = None

    @staticmethod
    def _stop(process):
        if process is None:
            return
        if process.poll() is None:
            try: process.terminate()
            except ProcessLookupError: pass
        try: process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            try: process.kill()
            except ProcessLookupError: pass
            process.wait(timeout=4)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream and not stream.closed:
                try: stream.close()
                except OSError: pass

    def _stop_children(self):
        with self.children_lock:
            decoder, self.decoder = self.decoder, None
            encoder, self.encoder = self.encoder, None
        self._stop(decoder)
        self._stop(encoder)
        if decoder is not None: self.stats['decoder_exited'] = decoder.poll() is not None
        if encoder is not None: self.stats['encoder_exited'] = encoder.poll() is not None

    def _pump(self, effect, decoder, encoder):
        try:
            while not self.stop_requested.is_set():
                block = bytearray()
                while len(block) < CHUNK and not self.stop_requested.is_set():
                    part = os.read(decoder.stdout.fileno(), CHUNK-len(block))
                    if not part:
                        break
                    block.extend(part)
                if not block:
                    break
                if len(block) % 4:
                    raise RuntimeError('Decoder returned incomplete stereo frames.')
                raw = bytes(block)
                started = time.monotonic()
                result = effect.process(raw) if effect else raw
                elapsed = (time.monotonic()-started)*1000
                if len(result) != len(raw):
                    raise RuntimeError('Effect changed the chunk length.')
                self.stats['longest_chunk_ms'] = max(self.stats['longest_chunk_ms'], elapsed)
                self.stats['input_energy'] += sum(x*x for (x,) in struct.iter_unpack('<h', raw))
                self.stats['output_energy'] += sum(x*x for (x,) in struct.iter_unpack('<h', result))
                self.stats['chunks'] += 1; self.stats['frames'] += len(raw)//4
                if effect: self.stats['clipped_samples'] = effect.clipped_samples
                view = memoryview(result)
                while view and not self.stop_requested.is_set():
                    count = os.write(encoder.stdin.fileno(), view)
                    if count <= 0: raise RuntimeError('Encoder closed.')
                    view = view[count:]
        except (BrokenPipeError, OSError) as error:
            if not self.stop_requested.is_set(): self.child_error = type(error).__name__
        except Exception as error:
            if not self.stop_requested.is_set(): self.child_error = type(error).__name__ + ': ' + str(error)
        finally:
            if encoder.stdin and not encoder.stdin.closed:
                try: encoder.stdin.close()
                except OSError: pass

    def _run(self):
        pump = None
        try:
            client, peer = self.listener.accept()
            with client, ExitStack() as stack:
                if peer[0] != '127.0.0.1': raise RuntimeError('Non-loopback test client.')
                client.settimeout(10)
                request = bytearray()
                while b'\r\n\r\n' not in request and len(request) < 8192:
                    part = client.recv(4096)
                    if not part: raise RuntimeError('Test request incomplete.')
                    request.extend(part)
                if not bytes(request).startswith(b'GET /live/audio.ts HTTP/1.') or b'\r\n\r\n' not in request:
                    raise RuntimeError('Unexpected test request.')
                effect = None
                if self.enabled:
                    staged = stack.enter_context(stage_vst3(self.host, self.plugin))
                    self.stats['snapshot_signature'] = staged['signature']
                    self.snapshot_directory = staged['host'].parent
                    effect = stack.enter_context(Vst3LivePCM(staged['host'], staged['plugin'], CLASS_ID,
                                                            parameters=[{'id': GAIN, 'value': .5}]))
                    self.stats['effect_latency_frames'] = effect.latency_frames
                source = f'http://127.0.0.1:{self.upstream_port}/live/audio.ts'
                with self.children_lock:
                    if self.stop_requested.is_set(): raise RuntimeError('Synthetic relay was stopped.')
                    self.decoder = subprocess.Popen([*self.ffmpeg_prefix, '-nostdin', '-v', 'error',
                        '-f', 'mpegts', '-probesize', '8192', '-analyzeduration', '100000', '-i', source,
                        '-vn', '-sn', '-dn', '-ac', '2', '-ar', '48000', '-f', 's16le', 'pipe:1'],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                    self.encoder = subprocess.Popen([*self.ffmpeg_prefix, '-nostdin', '-v', 'error',
                        '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0', '-vn', '-sn', '-dn',
                        '-c:a', 'aac', '-b:a', '160k', '-muxdelay', '0', '-flush_packets', '1', '-f', 'mpegts', 'pipe:1'],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                    decoder, encoder = self.decoder, self.encoder
                pump = threading.Thread(target=self._pump, args=(effect, decoder, encoder), daemon=True)
                pump.start()
                client.sendall(b'HTTP/1.0 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n')
                with self.capture.open('xb') as capture:
                    os.chmod(self.capture, 0o600)
                    total = 0
                    while not self.stop_requested.is_set():
                        readable, _, _ = select.select([encoder.stdout], [], [], 15)
                        if not readable: raise RuntimeError('Synthetic encoder stalled.')
                        body = os.read(encoder.stdout.fileno(), 16384)
                        if not body: break
                        now = time.monotonic_ns(); end = total + len(body)
                        if end > 8*1024*1024 or len(self.chunks) >= 20000:
                            raise RuntimeError('Synthetic capture limit exceeded.')
                        capture.write(body); self.chunks.append({'start': total, 'end': end, 'monotonic_ns': now}); total = end
                        try: client.sendall(body); self.sent_bytes += len(body)
                        except (BrokenPipeError, ConnectionResetError, socket.timeout): break
                self.stop_requested.set()
                self._stop_children()
                if pump: pump.join(timeout=5)
                if pump and pump.is_alive(): raise RuntimeError('Synthetic PCM thread did not stop.')
                if self.child_error: raise RuntimeError('Synthetic PCM relay: ' + self.child_error)
        except Exception as error:
            self.error = type(error).__name__ + ': ' + str(error)
        finally:
            self.stop_requested.set()
            self._stop_children()
            if pump: pump.join(timeout=5)
            self.listener.close()
            if self.snapshot_directory is not None:
                self.stats['snapshot_removed'] = not self.snapshot_directory.exists()

    def close(self):
        self.stop_requested.set()
        try: self.listener.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        super().close()
        self._stop_children()
        if self.worker.is_alive() and threading.current_thread() is not self.worker:
            self.worker.join(timeout=8)
