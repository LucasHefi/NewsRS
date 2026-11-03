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

from sandbox_playback_lease import LeaseProblem


FRAMES = 4800  # Write 100 ms at a time; encoder and client buffers add latency.
CHECK_SECONDS = 1.0


def stream_live(handler, initial, snapshot, audio, append_compatible, live_rules, status_token, bridge_error, lease):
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
        skip_invalid = False
        skipped = set()
        retry_after = {}
        played_any = False
        next_check = 0.0
        deadline = time.monotonic()
        phase = 'starting'

        def refresh():
            nonlocal revision, entries, repeat, skip_invalid
            repeat, skip_invalid = live_rules(server)
            candidate = snapshot(server, allow_empty=True, allow_invalid=True)
            if not append_compatible(revision, entries, candidate):
                raise ValueError('playlist changed')
            revision, entries = candidate
            if not skip_invalid and any(not row[3] for row in entries):
                raise ValueError('playlist contains invalid entries')

        def check_audio():
            if identity is None:
                return True
            if not entries[index][3]:
                return False
            try:
                _, etag, length = audio(server, identity[0], identity[1], head=True)
            except bridge_error as error:
                if skip_invalid and error.status in (404, 409):
                    return False
                raise
            return (etag, length) == identity[2:]

        def mark_skipped(identifier):
            nonlocal phase
            skipped.add(identifier)
            # Avoid a busy loop if every entry is invalid, while permitting
            # transiently unavailable or repaired files to be retried.
            retry_after[identifier] = time.monotonic() + CHECK_SECONDS
            server.update_live(status_token, 'starting', skipped=len(skipped), last_skipped_entry_id=identifier)
            phase = 'starting'

        def playable(row):
            return row[3] and retry_after.get(row[0], 0.0) <= time.monotonic()

        try:
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_check:
                    refresh()
                    next_check = time.monotonic() + CHECK_SECONDS
                    if identity is not None and not check_audio():
                        if not skip_invalid:
                            raise ValueError('audio changed')
                        current.close(); current = None
                        mark_skipped(identity[0]); identity = None
                        phase = 'starting'; index += 1
                if current is None and entries and index >= len(entries):
                    # With repeat, one pass is traversed at most once before
                    # waiting. Without repeat, retry only if no track has yet
                    # played and every original candidate was skipped.
                    if (repeat or (skip_invalid and not played_any and skipped)) and any(playable(row) for row in entries):
                        index = 0
                if current is None and index < len(entries):
                    identifier, frames, _, valid = entries[index]
                    if skip_invalid and not playable(entries[index]):
                        mark_skipped(identifier); index += 1
                        continue
                    if not valid:
                        raise ValueError('playlist entry is invalid')
                    try:
                        data, etag, length = audio(server, identifier, frames)
                    except bridge_error as error:
                        if not skip_invalid or error.status not in (404, 409):
                            raise
                        refresh()
                        if not skip_invalid:
                            raise
                        mark_skipped(identifier); index += 1
                        continue
                    identity = (identifier, frames, etag, length)
                    refresh()
                    if not check_audio():
                        if not skip_invalid:
                            raise ValueError('audio changed')
                        mark_skipped(identifier); identity = None; data = None; index += 1
                        continue
                    current = wave.open(io.BytesIO(data), 'rb')
                    data = None
                    played_any = True
                    # A slow file read must not make later audio race ahead.
                    deadline = max(deadline, time.monotonic())
                if lease is not None:
                    try:
                        lease.report(identity[0] if identity is not None else None)
                    except LeaseProblem as error:
                        if error.kind != 'not_playable' or identity is None or not skip_invalid:
                            raise
                        refresh()
                        if not skip_invalid:
                            raise
                        current.close(); current = None
                        mark_skipped(identity[0]); identity = None
                        index += 1; next_check = 0.0
                        continue
                if current is None:
                    waiting = 'waiting_invalid' if entries and skipped and not any(playable(row) for row in entries) else 'waiting'
                    if phase != waiting:
                        server.update_live(status_token, waiting)
                        phase = waiting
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
            if server.stopping.is_set():
                break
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
        feeder.join(timeout=2 if server.stopping.is_set() else 9)
        process.stdout.close()
        if not sent_headers:
            handler.close_connection = True
