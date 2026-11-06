"""Experimental, single-listener, real-time MPEG-TS playlist stream.

This module is called by the loopback bridge after its client checks. It never
accepts file paths or credentials from the listener. The scoped agent remains
the authority for playlist validity and for each complete, verified WAV.
"""
import io
import os
import queue
import select
import subprocess
import sys
import threading
import time
import wave

from sandbox_playback_lease import LeaseProblem
from sandbox_live_mix import LiveEffectMix
from sandbox_live_vst3 import LiveEffectError


FRAMES = 4800  # Write 100 ms at a time; encoder and client buffers add latency.
CHECK_SECONDS = 1.0
MAX_SKIPPED_IDENTITIES = 1000
# A scheduling target, not a bound on downstream buffering or revocation time.
ENCODER_LEAD_SECONDS = 0.3


class WindowsPipeReader:
    """Bounded, interruptible polling of a Windows subprocess pipe."""
    def __init__(self, stream):
        self.stream = stream
        self.items = queue.Queue(maxsize=8)
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._read, name='newsrs-encoder-output', daemon=True)
        self.thread.start()

    def _read(self):
        while not self.stopping.is_set():
            try: item = os.read(self.stream.fileno(), 16384)
            except OSError as error: item = error
            while not self.stopping.is_set():
                try:
                    self.items.put(item, timeout=.2)
                    break
                except queue.Full:
                    pass
            if isinstance(item, OSError) or not item:
                break

    def read(self, timeout=1):
        try: item = self.items.get(timeout=timeout)
        except queue.Empty: return None
        if isinstance(item, OSError): raise item
        return item

    def close(self):
        self.stopping.set()
        self.thread.join(timeout=2)


class FeedPacer:
    """Keep a bounded lead in the encoder while retaining realtime pacing."""
    def __init__(self, now):
        self.deadline = now - ENCODER_LEAD_SECONDS

    def start_track(self, now):
        # A slow read can consume the lead, but never permits an unbounded burst.
        self.deadline = max(self.deadline, now - ENCODER_LEAD_SECONDS)

    def after_write(self, frames, now):
        self.deadline += frames / 48000
        delay = self.deadline - now
        if delay < -0.5:
            self.deadline = now - ENCODER_LEAD_SECONDS
            return 0.0
        return max(0.0, delay)


def stream_live(handler, initial, snapshot, audio, compatible, live_rules, status_token, bridge_error, lease, checkpoint=None):
    server = handler.server
    effect = getattr(server, 'effect_client', None)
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
        current = None
        identity = None
        repeat = False
        skip_invalid = False
        skipped = set()
        retry_after = {}
        consumed = set(checkpoint[2]) if checkpoint else set()
        deferred = set(checkpoint[3]) if checkpoint else set()
        played_any = checkpoint[4] if checkpoint else False
        resume_pending = checkpoint[5] if checkpoint else None
        next_check = 0.0
        pacer = FeedPacer(time.monotonic())
        phase = 'starting'
        used_effect_entries = {}
        effect_reset_needed = False
        reset_thread = None
        reset_done = None
        reset_error = None
        reset_bypassed = False
        fallback = False

        def write_pcm(chunk):
            view = memoryview(chunk)
            while view and not stop.is_set():
                written = os.write(process.stdin.fileno(), view)
                if written <= 0:
                    raise OSError('encoder input closed')
                view = view[written:]
            return pacer.after_write(len(chunk) // 4, time.monotonic())

        def save_checkpoint():
            if not stop.is_set():
                # Replay an interrupted track from its beginning; bytes given
                # to the encoder do not prove what the listener has played.
                interrupted = identity[0] if current is not None and identity is not None else resume_pending
                replay = {interrupted} if interrupted is not None else set()
                server.checkpoint_live(status_token, revision, entries, consumed - replay, deferred, played_any, interrupted)

        def refresh():
            nonlocal revision, entries, repeat, skip_invalid, effect_reset_needed
            repeat, skip_invalid = live_rules(server)
            candidate = snapshot(server, allow_empty=True, allow_invalid=True)
            if not compatible(revision, entries, candidate):
                raise ValueError('playlist changed')
            revision, entries = candidate
            if not skip_invalid and any(not row[3] for row in entries):
                raise ValueError('playlist contains invalid entries')
            if effect is not None and used_effect_entries:
                current_rows = {row[0]: row for row in entries}
                if any(identifier not in current_rows or not current_rows[identifier][3]
                       or current_rows[identifier][1] != frames
                       for identifier, frames in used_effect_entries.items()):
                    # An effect can retain a prior track beyond its advertised
                    # latency. Reset its state before submitting further audio.
                    effect_reset_needed = True
            active_ids = {row[0] for row in entries}
            consumed.intersection_update(active_ids)
            deferred.intersection_update(active_ids)
            for identifier in list(retry_after):
                if identifier not in active_ids:
                    del retry_after[identifier]
            save_checkpoint()

        def current_row():
            return next((row for row in entries if identity is not None and row[0] == identity[0]), None)

        def check_audio():
            if identity is None:
                return True
            row = current_row()
            if row is None or not row[3] or row[1] != identity[1]:
                return False
            try:
                _, etag, length = audio(server, identity[0], identity[1], head=True)
            except bridge_error as error:
                if error.status in (404, 409):
                    return False
                raise
            return (etag, length) == identity[2:]

        def mark_skipped(identifier):
            nonlocal phase
            if len(skipped) < MAX_SKIPPED_IDENTITIES:
                skipped.add(identifier)
            deferred.add(identifier)
            # Avoid a busy loop if every entry is invalid, while permitting
            # transiently unavailable or repaired files to be retried.
            retry_after[identifier] = time.monotonic() + CHECK_SECONDS
            server.update_live(status_token, 'starting', skipped=len(skipped), last_skipped_entry_id=identifier)
            phase = 'starting'
            save_checkpoint()

        def playable(row):
            return row[3] and retry_after.get(row[0], 0.0) <= time.monotonic()

        def removed():
            return identity is not None and current_row() is None

        def end_current(*, invalidate=False):
            nonlocal current, identity, phase, effect_reset_needed
            if invalidate and effect is not None and identity is not None and identity[0] in used_effect_entries:
                effect_reset_needed = True
            if current is not None:
                current.close()
                # Invalidate any command for this occurrence before the next
                # entry (including a repeat of the same entry) can begin.
                server.update_live(status_token, 'starting')
            current = None; identity = None; phase = 'starting'
            save_checkpoint()

        def start_effect_reset():
            nonlocal effect_reset_needed, reset_thread, reset_done, reset_error, reset_bypassed, phase
            reset_bypassed = server.begin_effect_reset(status_token, effect.latency_frames, effect.clipped_samples)
            phase = 'resetting'
            used_effect_entries.clear()
            effect_reset_needed = False
            reset_done = threading.Event()
            reset_error = []
            def restart():
                try:
                    effect.end()
                    if not stop.is_set():
                        effect.begin()
                except Exception:
                    reset_error.append(True)
                finally:
                    reset_done.set()
            reset_thread = threading.Thread(target=restart, name='newsrs-live-effect-reset', daemon=True)
            reset_thread.start()

        def clear_fallback_audio():
            nonlocal effect_reset_needed, mixer
            # A dead effect is never relaunched in the same connection. A
            # fresh delay line discards old tracks before continuing dry.
            mixer = LiveEffectMix(effect.latency_frames, bypassed=True)
            used_effect_entries.clear()
            effect_reset_needed = False

        try:
            if effect is not None:
                effect.begin()
                mixer = LiveEffectMix(effect.latency_frames)
                if not server.activate_live_effect(status_token, effect.latency_frames):
                    raise ValueError('live session stopped')
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_check:
                    refresh()
                    next_check = time.monotonic() + CHECK_SECONDS
                    if removed():
                        end_current(invalidate=True)
                    elif identity is not None and not check_audio():
                        # A concurrent removal can land after the snapshot but
                        # before HEAD. Recheck before classifying it as damage.
                        refresh()
                        if removed():
                            end_current(invalidate=True)
                        elif not skip_invalid:
                            raise ValueError('audio changed')
                        else:
                            mark_skipped(identity[0]); end_current(invalidate=True)
                if effect_reset_needed and reset_thread is None:
                    if fallback:
                        clear_fallback_audio()
                    else:
                        start_effect_reset()
                if reset_thread is not None:
                    if not reset_done.is_set():
                        if lease is not None:
                            lease.report(None)
                        delay = write_pcm(bytes(FRAMES * 4))
                        if delay > 0:
                            stop.wait(delay)
                        continue
                    reset_thread.join()
                    reset_thread = None; reset_done = None
                    if reset_error or not effect.active:
                        raise ValueError('effect reset failed')
                    mixer = LiveEffectMix(effect.latency_frames, bypassed=reset_bypassed)
                    if not server.activate_live_effect(status_token, effect.latency_frames, bypassed=reset_bypassed):
                        raise ValueError('live session stopped')
                    phase = 'starting'
                if current is None:
                    candidates = [row for row in entries if row[0] not in consumed and row[0] not in deferred]
                    if not candidates and skip_invalid:
                        # A skipped entry that has not started may become
                        # playable again after another track has finished.
                        # Retry only those entries, never completed tracks.
                        retryable = {row[0] for row in entries
                                     if row[0] in deferred and row[0] not in consumed and playable(row)}
                        if retryable:
                            deferred.difference_update(retryable)
                            save_checkpoint()
                            candidates = [row for row in entries if row[0] in retryable]
                    if not candidates and entries and (repeat or (skip_invalid and not played_any)) and any(playable(row) for row in entries):
                        if repeat:
                            consumed.clear()
                        deferred.clear()
                        save_checkpoint()
                        candidates = [row for row in entries if row[0] not in consumed]
                else:
                    candidates = []
                if current is None and candidates:
                    row = next((row for row in candidates if row[0] == resume_pending), candidates[0])
                    if resume_pending is not None and row[0] != resume_pending:
                        resume_pending = None
                        save_checkpoint()
                    identifier, frames, _, valid = row
                    if skip_invalid and not playable(row):
                        resume_pending = None
                        mark_skipped(identifier)
                        continue
                    if not valid:
                        raise ValueError('playlist entry is invalid')
                    try:
                        data, etag, length = audio(server, identifier, frames)
                    except bridge_error as error:
                        if error.status not in (404, 409):
                            raise
                        refresh()
                        if not any(row[0] == identifier for row in entries):
                            continue
                        if not skip_invalid:
                            raise
                        resume_pending = None
                        mark_skipped(identifier)
                        continue
                    identity = (identifier, frames, etag, length)
                    refresh()
                    if removed():
                        identity = None; data = None
                        continue
                    if not check_audio():
                        refresh()
                        if removed():
                            identity = None; data = None
                            continue
                        if not skip_invalid:
                            raise ValueError('audio changed')
                        resume_pending = None
                        mark_skipped(identifier); identity = None; data = None
                        continue
                    current = wave.open(io.BytesIO(data), 'rb')
                    resume_pending = None
                    data = None
                    consumed.add(identifier)
                    played_any = True
                    save_checkpoint()
                    # Keep the lead bounded even after a slow file read.
                    pacer.start_track(time.monotonic())
                if lease is not None:
                    try:
                        lease.report(identity[0] if identity is not None else None)
                    except LeaseProblem as error:
                        if error.kind != 'not_playable' or identity is None:
                            raise
                        refresh()
                        if removed():
                            end_current(invalidate=True); next_check = 0.0
                            continue
                        if not skip_invalid:
                            raise
                        mark_skipped(identity[0]); end_current(invalidate=True); next_check = 0.0
                        continue
                if effect_reset_needed and reset_thread is None:
                    if fallback:
                        clear_fallback_audio()
                    else:
                        start_effect_reset()
                        continue
                if current is None:
                    waiting = 'waiting_invalid' if entries and skipped and not any(playable(row) for row in entries) else 'waiting'
                    if phase != waiting:
                        server.update_live(status_token, waiting)
                        phase = waiting
                    chunk = bytes(FRAMES * 4)
                else:
                    if server.consume_skip(status_token):
                        if effect is not None:
                            effect_reset_needed = True
                        end_current()
                        next_check = 0.0
                        continue
                    if phase != 'sending':
                        server.update_live(status_token, 'sending', identity[0])
                        phase = 'sending'
                    chunk = current.readframes(FRAMES)
                    if not chunk:
                        end_current()
                        # Recheck at every boundary; the UI can change the rule
                        # or append an item while the preceding track plays.
                        next_check = 0.0
                        continue
                if len(chunk) % 4:
                    raise ValueError('invalid audio frames')
                if effect is not None:
                    if fallback:
                        chunk = mixer.fallback(chunk)
                    else:
                        try:
                            wet = effect.process(chunk)
                        except LiveEffectError:
                            if getattr(server, 'effect_on_failure', 'stop') != 'dry' or stop.is_set():
                                raise
                            # The entire failed wet chunk is discarded. The
                            # pre-existing latency-aligned dry path continues.
                            fallback = True
                            server.update_live_effect(status_token, 'fallback', effect.latency_frames, effect.clipped_samples)
                            chunk = mixer.fallback(chunk)
                        else:
                            bypassed = server.effect_target(status_token)
                            chunk, transition_complete = mixer.process(chunk, wet, bypassed)
                            server.update_live_effect(status_token, 'active', effect.latency_frames, effect.clipped_samples)
                    if identity is not None:
                        used_effect_entries[identity[0]] = identity[1]
                delay = write_pcm(chunk)
                if effect is not None and not fallback and not stop.is_set() and transition_complete:
                    server.finish_effect_transition(status_token, bypassed)
                if delay > 0:
                    stop.wait(delay)
        except Exception:
            # The stream fails closed on any upstream, validation or encoder
            # error. Never return error bodies or token values to a listener.
            if not stop.is_set():
                server.update_live(status_token, 'failed')
                if effect is not None:
                    server.update_live_effect(status_token, 'failed', effect.latency_frames, effect.clipped_samples)
        finally:
            if current is not None:
                current.close()
            if effect is not None and reset_thread is not None:
                effect.abort()
                reset_thread.join(timeout=1)
            elif effect is not None and effect.active:
                try:
                    effect.end()
                    server.update_live_effect(status_token, 'ready', effect.latency_frames, effect.clipped_samples)
                except Exception:
                    effect.abort()
                    server.update_live_effect(status_token, 'failed', effect.latency_frames, effect.clipped_samples)
            try:
                process.stdin.close()
            except OSError:
                pass
            finished.set()

    feeder = threading.Thread(target=feed, name='newsrs-live-feed', daemon=True)
    feeder.start()
    sent_headers = False
    windows_reader = WindowsPipeReader(process.stdout) if sys.platform == 'win32' else None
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
            if windows_reader is not None:
                chunk = windows_reader.read()
            else:
                ready, _, _ = select.select([process.stdout], [], [], 1)
                chunk = os.read(process.stdout.fileno(), 16384) if ready else None
            if chunk is not None:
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
        if feeder.is_alive() and effect is not None:
            # Wake a feeder waiting on the private channel; never reuse an
            # uncertain request/reply pair after disconnect or shutdown.
            effect.abort()
            feeder.join(timeout=1)
        process.stdout.close()
        if windows_reader is not None:
            windows_reader.close()
        if not sent_headers:
            handler.close_connection = True
