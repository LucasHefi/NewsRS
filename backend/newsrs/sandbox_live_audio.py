"""Experimental, single-listener, real-time MPEG-TS playlist stream.

This module is called by the loopback bridge after its client checks. It never
accepts file paths or credentials from the listener. The scoped agent remains
the authority for playlist validity and for each complete, verified WAV.
"""
import io
import os
import select
import subprocess
import threading
import time
import wave


FRAMES = 4800  # Write 100 ms at a time; encoder and client buffers add latency.
CHECK_SECONDS = 1.0


def stream_live(handler, initial, snapshot, audio, append_compatible, repeat_enabled, status_token):
    server = handler.server
    command = [str(server.ffmpeg), '-nostdin', '-v', 'error', '-protocol_whitelist', 'pipe',
               '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0',
               '-vn', '-sn', '-dn', '-c:a', 'aac', '-b:a', '160k',
               '-muxdelay', '0', '-flush_packets', '1', '-f', 'mpegts', 'pipe:1']
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, close_fds=True, bufsize=0)
    stop = threading.Event()
    finished = threading.Event()

    def feed():
        revision, entries = initial
        index = 0
        current = None
        identity = None
        repeat = False
        next_check = 0.0
        deadline = time.monotonic()
        phase = 'starting'

        def refresh():
            nonlocal revision, entries
            candidate = snapshot(server, allow_empty=True)
            if not append_compatible(revision, entries, candidate):
                raise ValueError('playlist changed')
            revision, entries = candidate

        def check_audio():
            if identity is not None:
                _, etag, length = audio(server, identity[0], identity[1], head=True)
                if (etag, length) != identity[2:]:
                    raise ValueError('audio changed')

        try:
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_check:
                    refresh()
                    check_audio()
                    repeat = repeat_enabled(server)
                    next_check = time.monotonic() + CHECK_SECONDS
                if current is None and entries and index >= len(entries) and repeat:
                    # Observe appends and the latest rule before wrapping so a
                    # new tail takes precedence over replaying from the start.
                    refresh()
                    repeat = repeat_enabled(server)
                    if repeat and index >= len(entries):
                        index = 0
                if current is None and index < len(entries):
                    identifier, frames, _ = entries[index]
                    data, etag, length = audio(server, identifier, frames)
                    identity = (identifier, frames, etag, length)
                    refresh()
                    check_audio()
                    current = wave.open(io.BytesIO(data), 'rb')
                    data = None
                    # A slow file read must not make later audio race ahead.
                    deadline = max(deadline, time.monotonic())
                if current is None:
                    if phase != 'waiting':
                        server.update_live(status_token, 'waiting')
                        phase = 'waiting'
                    chunk = bytes(FRAMES * 4)
                else:
                    if phase != 'sending':
                        server.update_live(status_token, 'sending', identity[0])
                        phase = 'sending'
                    chunk = current.readframes(FRAMES)
                    if not chunk:
                        current.close()
                        current = None
                        identity = None
                        phase = 'starting'
                        index += 1
                        # Recheck at every boundary; the UI can change the rule
                        # or append an item while the preceding track plays.
                        next_check = 0.0
                        continue
                if len(chunk) % 4:
                    raise ValueError('invalid audio frames')
                view = memoryview(chunk)
                while view and not stop.is_set():
                    written = os.write(process.stdin.fileno(), view)
                    if written <= 0:
                        raise OSError('encoder input closed')
                    view = view[written:]
                deadline += len(chunk) / (48000 * 4)
                delay = deadline - time.monotonic()
                if delay > 0:
                    stop.wait(delay)
                elif delay < -0.5:
                    deadline = time.monotonic()
        except Exception:
            # The stream fails closed on any upstream, validation or encoder
            # error. Never return error bodies or token values to a listener.
            if not stop.is_set():
                server.update_live(status_token, 'failed')
        finally:
            if current is not None:
                current.close()
            try:
                process.stdin.close()
            except OSError:
                pass
            finished.set()

    feeder = threading.Thread(target=feed, name='newsrs-live-feed', daemon=True)
    feeder.start()
    sent_headers = False
    try:
        handler.send_response_only(200)
        for key, value in (('Content-Type', 'video/mp2t'), ('Cache-Control', 'private, no-store'),
                           ('X-Content-Type-Options', 'nosniff'), ('Connection', 'close')):
            handler.send_header(key, value)
        handler.end_headers()
        handler.close_connection = True
        sent_headers = True
        last_output = time.monotonic()
        while True:
            ready, _, _ = select.select([process.stdout], [], [], 1)
            if ready:
                chunk = os.read(process.stdout.fileno(), 16384)
                if not chunk:
                    if not stop.is_set():
                        server.update_live(status_token, 'failed')
                    break
                last_output = time.monotonic()
                handler.wfile.write(chunk)
                handler.wfile.flush()
            elif finished.is_set() and process.poll() is not None:
                break
            elif time.monotonic() - last_output > 10:
                server.update_live(status_token, 'failed')
                break
    except (OSError, ValueError):
        # A client may disappear while a long-lived response is being sent.
        pass
    finally:
        stop.set()
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                process.wait(timeout=2)
        feeder.join(timeout=9)
        process.stdout.close()
        if not sent_headers:
            handler.close_connection = True
