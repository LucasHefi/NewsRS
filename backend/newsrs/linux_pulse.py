"""Bounded libpulse operations against the desktop's local PipeWire-Pulse socket."""
from contextlib import contextmanager
import ctypes as c
from dataclasses import dataclass
from functools import lru_cache
import os
import time


class PulseError(RuntimeError):
    pass


class PulseUnavailable(PulseError):
    pass


POINTER = c.c_void_p
UINT32 = c.c_uint32
INT = c.c_int
STRING = c.c_char_p
INVALID_INDEX = 0xFFFFFFFF
CONTEXT_READY = 4
CONTEXT_FAILED = (5, 6)
STREAM_READY = 2
STREAM_FAILED = (3, 4)
NO_AUTOSPAWN = 1
INTERPOLATE_TIMING = 0x0002
AUTO_TIMING_UPDATE = 0x0008
DONT_MOVE = 0x200
PCM_RATE = 48000
FRAME_BYTES = 4
WAIT_SECONDS = 2.0


class SampleSpec(c.Structure):
    _fields_ = [('format', INT), ('rate', UINT32), ('channels', c.c_uint8)]


class ChannelMap(c.Structure):
    _fields_ = [('channels', c.c_uint8), ('map', INT * 32)]


class Volume(c.Structure):
    _fields_ = [('channels', c.c_uint8), ('values', UINT32 * 32)]


# These prefixes match the public pa_sink_info and pa_server_info ABI.
class SinkInfo(c.Structure):
    _fields_ = [
        ('name', STRING), ('index', UINT32), ('description', STRING),
        ('sample_spec', SampleSpec), ('channel_map', ChannelMap),
        ('owner_module', UINT32), ('volume', Volume), ('mute', INT),
        ('monitor_source', UINT32), ('monitor_source_name', STRING),
        ('latency', c.c_uint64), ('driver', STRING), ('flags', INT),
        ('proplist', POINTER),
    ]


class ServerInfo(c.Structure):
    _fields_ = [
        ('user_name', STRING), ('host_name', STRING), ('server_version', STRING),
        ('server_name', STRING), ('sample_spec', SampleSpec), ('default_sink_name', STRING),
    ]


class BufferAttr(c.Structure):
    _fields_ = [(key, UINT32) for key in ('maxlength', 'tlength', 'prebuf', 'minreq', 'fragsize')]


SINK_CALLBACK = c.CFUNCTYPE(None, POINTER, c.POINTER(SinkInfo), INT, POINTER)
SERVER_CALLBACK = c.CFUNCTYPE(None, POINTER, c.POINTER(ServerInfo), POINTER)
INDEX_CALLBACK = c.CFUNCTYPE(None, POINTER, UINT32, POINTER)
SUCCESS_CALLBACK = c.CFUNCTYPE(None, POINTER, INT, POINTER)


@lru_cache(maxsize=1)
def _library():
    try:
        library = c.CDLL('libpulse.so.0')
    except OSError as error:
        raise PulseUnavailable('Knihovna libpulse není dostupná.') from error
    signatures = {
        'pa_mainloop_new': (POINTER,),
        'pa_mainloop_get_api': (POINTER, POINTER),
        'pa_mainloop_iterate': (INT, POINTER, INT, POINTER),
        'pa_mainloop_free': (None, POINTER),
        'pa_context_new': (POINTER, POINTER, STRING),
        'pa_context_connect': (INT, POINTER, STRING, INT, POINTER),
        'pa_context_get_state': (INT, POINTER),
        'pa_context_disconnect': (None, POINTER),
        'pa_context_unref': (None, POINTER),
        'pa_context_get_server_info': (POINTER, POINTER, SERVER_CALLBACK, POINTER),
        'pa_context_get_sink_info_list': (POINTER, POINTER, SINK_CALLBACK, POINTER),
        'pa_context_load_module': (POINTER, POINTER, STRING, STRING, INDEX_CALLBACK, POINTER),
        'pa_context_unload_module': (POINTER, POINTER, UINT32, SUCCESS_CALLBACK, POINTER),
        'pa_operation_cancel': (None, POINTER),
        'pa_operation_unref': (None, POINTER),
        'pa_proplist_from_string': (POINTER, STRING),
        'pa_proplist_gets': (STRING, POINTER, STRING),
        'pa_proplist_free': (None, POINTER),
        'pa_stream_new_with_proplist': (POINTER, POINTER, STRING, POINTER, POINTER, POINTER),
        'pa_stream_connect_playback': (INT, POINTER, STRING, POINTER, INT, POINTER, POINTER),
        'pa_stream_get_state': (INT, POINTER),
        'pa_stream_get_device_index': (UINT32, POINTER),
        'pa_stream_get_device_name': (STRING, POINTER),
        'pa_stream_get_time': (INT, POINTER, POINTER),
        'pa_stream_writable_size': (c.c_size_t, POINTER),
        'pa_stream_write': (INT, POINTER, POINTER, c.c_size_t, POINTER, c.c_int64, INT),
        'pa_stream_drain': (POINTER, POINTER, SUCCESS_CALLBACK, POINTER),
        'pa_stream_disconnect': (INT, POINTER),
        'pa_stream_unref': (None, POINTER),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(library, name)
        function.restype = result
        function.argtypes = arguments
    return library


def _text(value: bytes | None) -> str:
    return (value or b'').decode('utf-8', errors='replace')


@dataclass(frozen=True)
class Sink:
    name: str
    label: str
    index: int
    monitor: str
    hardware: bool
    owner: str


class Connection:
    def __init__(self, socket_path):
        self.audio = _library()
        self.socket = os.fsencode(socket_path)
        self.loop = None
        self.context = None

    def __enter__(self):
        lib = self.audio
        self.loop = lib.pa_mainloop_new()
        if not self.loop:
            raise PulseUnavailable('Zvukovou službu nelze inicializovat.')
        try:
            self.context = lib.pa_context_new(lib.pa_mainloop_get_api(self.loop), b'NewsRS')
            if not self.context or lib.pa_context_connect(
                self.context, b'unix:' + self.socket, NO_AUTOSPAWN, None
            ) < 0:
                raise PulseUnavailable('Místní PipeWire-Pulse není dostupný.')
            self.wait(lambda: lib.pa_context_get_state(self.context) == CONTEXT_READY)
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.context:
            self.audio.pa_context_disconnect(self.context)
            self.audio.pa_context_unref(self.context)
            self.context = None
        if self.loop:
            self.audio.pa_mainloop_free(self.loop)
            self.loop = None

    def wait(self, ready):
        limit = time.monotonic() + WAIT_SECONDS
        while True:
            if self.audio.pa_mainloop_iterate(self.loop, 0, None) < 0 or (
                self.audio.pa_context_get_state(self.context) in CONTEXT_FAILED
            ):
                raise PulseUnavailable('Spojení s místní zvukovou službou bylo přerušeno.')
            if ready():
                return
            if time.monotonic() >= limit:
                raise PulseUnavailable('Zvuková služba včas neodpověděla.')
            time.sleep(0.005)

    def finish(self, operation, ready):
        if not operation:
            raise PulseError('Zvuková služba odmítla požadavek.')
        try:
            self.wait(ready)
        finally:
            # Cancel delayed callbacks before releasing their Python references.
            self.audio.pa_operation_cancel(operation)
            self.audio.pa_operation_unref(operation)

    def server(self) -> tuple[str, str]:
        result = []

        @SERVER_CALLBACK
        def collect(_ctx, info, _data):
            if info:
                result.append((_text(info.contents.server_name), _text(info.contents.default_sink_name)))
            else:
                result.append(('', ''))

        self.finish(self.audio.pa_context_get_server_info(self.context, collect, None), lambda: bool(result))
        return result[0]

    def sinks(self) -> list[Sink]:
        result = []
        done = []

        @SINK_CALLBACK
        def collect(_ctx, info, end, _data):
            if end:
                done.append(end)
            elif info:
                sink = info.contents
                prop = self.audio.pa_proplist_gets
                def property_bytes(key):
                    return prop(sink.proplist, key) if sink.proplist else None

                api = property_bytes(b'device.api')
                owner = property_bytes(b'newsrs.output.owner')
                hardware = api in (b'alsa', b'bluez5') or bool(property_bytes(b'api.alsa.path'))
                result.append(Sink(
                    _text(sink.name), _text(sink.description), sink.index, _text(sink.monitor_source_name),
                    hardware, _text(owner),
                ))

        self.finish(self.audio.pa_context_get_sink_info_list(self.context, collect, None), lambda: bool(done))
        if done[0] < 0:
            raise PulseError('Zvukové výstupy nelze načíst.')
        return result

    def load_null_sink(self, arguments: bytes) -> int:
        result = []
        callback = INDEX_CALLBACK(lambda _ctx, index, _data: result.append(index))
        operation = self.audio.pa_context_load_module(self.context, b'module-null-sink', arguments, callback, None)
        self.finish(operation, lambda: bool(result))
        if result[0] == INVALID_INDEX:
            raise PulseError('PipeWire odmítl vytvořit virtuální výstup.')
        return result[0]

    def unload_module(self, index: int) -> None:
        result = []
        callback = SUCCESS_CALLBACK(lambda _ctx, success, _data: result.append(success))
        self.finish(self.audio.pa_context_unload_module(self.context, index, callback, None), lambda: bool(result))
        if not result[0]:
            raise PulseError('Vytvořený výstup se nepodařilo odebrat.')

    @contextmanager
    def playback(self, sink: Sink, *, monitoring: bool = False):
        lib = self.audio
        properties = lib.pa_proplist_from_string(
            b'application.id=org.newsrs.AudioOutput node.dont-fallback=true node.dont-move=true'
        )
        if not properties:
            raise PulseError('Parametry zvukového výstupu nelze připravit.')
        try:
            # PA_SAMPLE_S16LE, 48 kHz stereo, with a bounded queue.
            sample = SampleSpec(3, PCM_RATE, 2)
            stream = lib.pa_stream_new_with_proplist(self.context, b'NewsRS', c.byref(sample), None, properties)
        finally:
            lib.pa_proplist_free(properties)
        if not stream:
            raise PulseError('Zvukový výstup nelze otevřít.')
        try:
            name = sink.name.encode()
            # Preserve several PipeWire graph quanta under CPU load. Closing
            # the stream still discards queued audio for pause and seek.
            if monitoring:
                # The producer primes the monitor separately. If the monitor
                # falls behind, Pulse should insert silence without rebuffering.
                buffer = BufferAttr(76800, 57600, 0, 3840, INVALID_INDEX)
            else:
                buffer = BufferAttr(57600, 38400, 19200, 3840, INVALID_INDEX)
            flags = DONT_MOVE | INTERPOLATE_TIMING | AUTO_TIMING_UPDATE
            if lib.pa_stream_connect_playback(stream, name, c.byref(buffer), flags, None, None) < 0:
                raise PulseError('Vybraný zvukový výstup nelze otevřít.')
            output = Playback(self, stream, sink)
            self.wait(output.ready)
            output.check_target()
            yield output
        finally:
            lib.pa_stream_disconnect(stream)
            lib.pa_stream_unref(stream)


class Playback:
    def __init__(self, connection, stream, sink: Sink):
        self.connection = connection
        self.stream = stream
        self.sink = sink

    def ready(self):
        state = self.connection.audio.pa_stream_get_state(self.stream)
        if state in STREAM_FAILED:
            raise PulseError('Vybraný zvukový výstup byl odpojen nebo jej nelze otevřít.')
        return state == STREAM_READY

    def check_target(self):
        lib = self.connection.audio
        if (not self.ready() or lib.pa_stream_get_device_index(self.stream) != self.sink.index
                or _text(lib.pa_stream_get_device_name(self.stream)) != self.sink.name):
            raise PulseError('Vybraný zvukový výstup už není dostupný.')

    def write(self, pcm: bytes):
        if len(pcm) % FRAME_BYTES:
            raise ValueError('PCM musí obsahovat celé stereo snímky s16le.')
        lib = self.connection.audio
        pending = memoryview(pcm)

        def send():
            self.check_target()
            writable = lib.pa_stream_writable_size(self.stream)
            if writable == c.c_size_t(-1).value:
                raise PulseError('Zvukový výstup nepřijímá data.')
            size = min(writable, len(pending))
            size -= size % FRAME_BYTES
            if size and lib.pa_stream_write(self.stream, pending[:size].tobytes(), size, None, 0, 0) < 0:
                raise PulseError('Zápis do vybraného zvukového výstupu selhal.')
            return size

        while pending:
            written = 0

            def write_when_ready():
                nonlocal written
                written = send()
                return written > 0

            self.connection.wait(write_when_ready)
            pending = pending[written:]

    def played_seconds(self) -> float | None:
        microseconds = c.c_uint64()
        if self.connection.audio.pa_stream_get_time(self.stream, c.byref(microseconds)) < 0:
            return None
        return microseconds.value / 1_000_000

    def drain(self, *, cancelled=None):
        lib = self.connection.audio
        result = []
        callback = SUCCESS_CALLBACK(lambda _stream, success, _data: result.append(success))

        def finished():
            self.check_target()
            return bool(result) or (cancelled is not None and cancelled())

        self.connection.finish(lib.pa_stream_drain(self.stream, callback, None), finished)
        if result and not result[0]:
            raise PulseError('Zvukový výstup přehrání nedokončil.')
