"""Bounded loopback-only relay and timing analysis for synthetic MPEG-TS tests.

The relay is a measurement instrument, not a production proxy. It copies only
an opt-in test stream to a disposable file; socket scheduling and backpressure
can influence the timing being observed.
"""
import bisect
import math
import os
from pathlib import Path
import socket
import threading
import time


class LoopbackRelay:
    def __init__(self, upstream_port, capture):
        if type(upstream_port) is not int or not 1 <= upstream_port <= 65535:
            raise ValueError('Invalid upstream port')
        self.upstream_port = upstream_port
        self.capture = Path(capture)
        if not self.capture.is_absolute() or self.capture.exists() or self.capture.is_symlink():
            raise ValueError('Expected a new absolute capture path')
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0)); self.listener.listen(1); self.listener.settimeout(60)
        self.port = self.listener.getsockname()[1]
        self.chunks = []; self.error = None; self.sent_bytes = 0
        self.worker = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.worker.start()

    def _run(self):
        try:
            client, _ = self.listener.accept()
            with client:
                client.settimeout(10)
                request = bytearray()
                while b'\r\n\r\n' not in request and len(request) < 8192:
                    part = client.recv(4096)
                    if not part: raise RuntimeError('Relay request incomplete')
                    request.extend(part)
                if not bytes(request).startswith(b'GET /live/audio.ts HTTP/1.') or b'\r\n\r\n' not in request:
                    raise RuntimeError('Unexpected relay request')
                with socket.create_connection(('127.0.0.1', self.upstream_port), timeout=10) as upstream:
                    upstream.settimeout(15)
                    upstream.sendall((f'GET /live/audio.ts HTTP/1.1\r\nHost: 127.0.0.1:{self.upstream_port}\r\nConnection: close\r\n\r\n').encode('ascii'))
                    response = bytearray()
                    while b'\r\n\r\n' not in response and len(response) < 16384:
                        part = upstream.recv(16384)
                        if not part: raise RuntimeError('Relay upstream header incomplete')
                        response.extend(part)
                    header, separator, body = bytes(response).partition(b'\r\n\r\n')
                    if not separator or not header.startswith((b'HTTP/1.0 200 ', b'HTTP/1.1 200 ')) or b'transfer-encoding:' in header.lower():
                        raise RuntimeError('Unexpected relay upstream response')
                    client.sendall(header + separator)
                    with self.capture.open('xb') as capture:
                        os.chmod(self.capture, 0o600)
                        total = 0
                        while True:
                            if body:
                                now = time.monotonic_ns(); end = total + len(body)
                                if end > 8 * 1024 * 1024 or len(self.chunks) >= 20000: raise RuntimeError('Synthetic capture limit exceeded')
                                capture.write(body); self.chunks.append({'start': total, 'end': end, 'monotonic_ns': now}); total = end
                                try:
                                    client.sendall(body); self.sent_bytes += len(body)
                                except (BrokenPipeError, ConnectionResetError, socket.timeout):
                                    break
                            body = upstream.recv(16384)
                            if not body: break
        except Exception as error:
            self.error = f'{type(error).__name__}: {error}'
        finally:
            self.listener.close()

    def finish(self):
        self.worker.join(timeout=20)
        if self.worker.is_alive():
            self.listener.close()
            raise RuntimeError('Synthetic relay did not finish')
        if self.error: raise RuntimeError('Synthetic relay failed: ' + self.error)
        if not self.capture.is_file() or not self.chunks or self.sent_bytes < 188 * 100:
            raise RuntimeError('Synthetic relay capture incomplete')
        # The final upstream read may fail when sent after OBS disconnects.
        # Analyze only complete writes confirmed by sendall, not that tail.
        if self.sent_bytes > self.chunks[-1]['end']: raise RuntimeError('Invalid relay byte count')
        with self.capture.open('r+b') as capture:
            capture.truncate(self.sent_bytes)
        self.chunks = [dict(row, end=min(row['end'], self.sent_bytes)) for row in self.chunks if row['start'] < self.sent_bytes]

    def close(self):
        self.listener.close()


def summarize_packets(packets, chunks, record_start_ns):
    """Compare FFprobe AAC packet timing and bytes observed at the relay."""
    if not packets or not chunks or type(record_start_ns) is not int:
        raise ValueError('Missing packet timing data')
    ends = [row['end'] for row in chunks]
    if (chunks[0]['start'] != 0 or any(row['start'] < 0 or row['end'] <= row['start'] for row in chunks)
        or any(a['end'] != b['start'] or a['monotonic_ns'] > b['monotonic_ns'] for a,b in zip(chunks,chunks[1:]))):
        raise ValueError('Invalid relay byte positions')
    parsed = []
    missing = 0; unmapped = 0
    for sequence,packet in enumerate(packets):
        try:
            pts = float(packet['pts_time']); duration = float(packet['duration_time'])
            if not math.isfinite(pts) or not math.isfinite(duration) or duration <= 0: raise ValueError()
        except (ValueError, TypeError, KeyError):
            missing += 1; continue
        arrival = None; position = None
        try:
            position = int(packet['pos']); index = bisect.bisect_right(ends, position)
            if position >= 0 and index < len(chunks) and chunks[index]['start'] <= position < chunks[index]['end']:
                arrival = chunks[index]['monotonic_ns']
        except (ValueError, TypeError, KeyError):
            pass
        if arrival is None: unmapped += 1
        parsed.append((pts, duration, arrival, sequence, position))
    if len(parsed) < 100: raise ValueError('Too few timestamped audio packets')
    discontinuities = []
    for previous, current in zip(parsed, parsed[1:]):
        if current[3] != previous[3]+1: continue
        difference = current[0] - (previous[0] + previous[1])
        if abs(difference) > .002:
            discontinuities.append({'pts_seconds': round(current[0], 6), 'difference_ms': round(difference * 1000, 3),
                                    'observed_record_seconds': round((current[2]-record_start_ns)/1e9, 3) if current[2] is not None else None})
    delivery_gaps = []
    positioned=sorted((position,pts) for pts,_,arrival,_,position in parsed if arrival is not None)
    positions=[row[0] for row in positioned]
    for prior, current in zip(chunks, chunks[1:]):
        gap_ms = (current['monotonic_ns'] - prior['monotonic_ns']) / 1e6
        if gap_ms >= 100:
            position_index=bisect.bisect_left(positions,current['start'])
            delivery_gaps.append({'start_record_seconds': round((prior['monotonic_ns']-record_start_ns)/1e9, 3),
                                  'observed_record_seconds': round((current['monotonic_ns']-record_start_ns)/1e9, 3),
                                  'gap_ms': round(gap_ms, 3), 'byte_position': current['start'],
                                  'pts_before_seconds':round(positioned[position_index-1][1],6) if position_index else None,
                                  'pts_after_seconds':round(positioned[position_index][1],6) if position_index<len(positioned) else None})
    mapped = [(pts, arrival) for pts, _, arrival, _, _ in parsed if arrival is not None]
    if len(mapped)<10: raise ValueError('Too few packets mapped to relay arrival')
    first_pts,first_arrival = mapped[0]
    offsets = [((arrival-first_arrival)/1e9 - (pts-first_pts)) for pts, arrival in mapped]
    return {'packets_seen': len(packets), 'packets_with_time': len(parsed), 'packets_unusable': missing,
            'packets_with_arrival':len(mapped),'packets_without_arrival':unmapped,
            'pts_first_seconds': round(parsed[0][0], 6), 'pts_last_seconds': round(parsed[-1][0], 6),
            'pts_discontinuities_over_2ms': discontinuities, 'relay_gaps_at_least_100ms': delivery_gaps,
            'relative_arrival_offset_min_ms': round(min(offsets)*1000, 3),
            'relative_arrival_offset_max_ms': round(max(offsets)*1000, 3),
            'captured_bytes': chunks[-1]['end'], 'relay_chunk_count': len(chunks)}
