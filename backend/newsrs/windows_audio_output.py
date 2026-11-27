"""Local PCM playback on the explicitly selected Windows Core Audio endpoint."""
from contextlib import contextmanager
import ctypes as c
from functools import lru_cache
import time
from uuid import UUID

from newsrs.linux_pulse import FRAME_BYTES, PCM_RATE, PulseError, PulseUnavailable, Sink, WAIT_SECONDS

P = c.c_void_p
U32 = c.c_uint32
HR = c.c_int32
CLSCTX_ALL = 23
DEVICE_STATE_ACTIVE = 1
RENDER = 0
CAPTURE = 1
# AUTOCONVERTPCM and SRC_DEFAULT_QUALITY in shared mode.
CONVERT_PCM = 0x80000000 | 0x08000000
CABLE_INPUT = 'cable input'
CABLE_OUTPUT = 'cable output'
CABLE_PROVIDER = 'vb-audio virtual cable'
CABLE_OWNER = 'VB-CABLE'
PLAYBACK_FORM_FACTORS = {1, 2, 3, 5, 6, 7, 8, 9}


class GUID(c.Structure):
    _fields_ = [('data1', U32), ('data2', c.c_uint16), ('data3', c.c_uint16), ('data4', c.c_ubyte * 8)]


def _guid(value):
    return GUID.from_buffer_copy(UUID(value).bytes_le)


DEVICE_CLASS = _guid('BCDE0395-E52F-467C-8E3D-C4579291692E')
DEVICE_ENUMERATOR = _guid('A95664D2-9614-4F35-A746-DE8DB63617E6')
AUDIO_CLIENT = _guid('1CB9AD4C-DBFA-4C32-B178-C2F568A703B2')
RENDER_CLIENT = _guid('F294ACFC-3146-4483-A7BF-ADDCA7C260E2')


class PropertyKey(c.Structure):
    _fields_ = [('format', GUID), ('id', U32)]


class CountedArray(c.Structure):
    _fields_ = [('count', U32), ('data', P)]


class PropertyData(c.Union):
    _fields_ = [('value', U32), ('string', P), ('array', CountedArray)]


class PropertyVariant(c.Structure):
    _fields_ = [('kind', c.c_uint16), ('reserved', c.c_uint16 * 3), ('data', PropertyData)]


class WaveFormat(c.Structure):
    _layout_ = 'ms'
    _pack_ = 1
    _fields_ = [('format', c.c_uint16), ('channels', c.c_uint16), ('rate', U32), ('byte_rate', U32),
                ('frame_bytes', c.c_uint16), ('bits', c.c_uint16), ('extra', c.c_uint16)]


FRIENDLY_NAME = PropertyKey(_guid('A45C254E-DF1C-4EFD-8020-67D146A850E0'), 14)
INTERFACE_NAME = PropertyKey(_guid('026E516E-B814-414B-83CD-856D6FEF4822'), 2)
FORM_FACTOR = PropertyKey(_guid('1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E'), 0)
STEREO_PCM = WaveFormat(1, 2, PCM_RATE, PCM_RATE * FRAME_BYTES, FRAME_BYTES, 16, 0)


@lru_cache(maxsize=1)
def _ole():
    library = c.WinDLL('ole32')
    library.CoInitializeEx.argtypes = [P, U32]
    library.CoInitializeEx.restype = HR
    library.CoUninitialize.argtypes = []
    library.CoUninitialize.restype = None
    library.CoCreateInstance.argtypes = [c.POINTER(GUID), P, U32, c.POINTER(GUID), c.POINTER(P)]
    library.CoCreateInstance.restype = HR
    library.CoTaskMemFree.argtypes = [P]
    library.CoTaskMemFree.restype = None
    library.PropVariantClear.argtypes = [c.POINTER(PropertyVariant)]
    library.PropVariantClear.restype = HR
    return library


def _check(result, message, error=PulseError):
    if result < 0:
        raise error(f'{message} (WASAPI 0x{result & 0xFFFFFFFF:08X})')


def _method(pointer, slot, result, *arguments):
    table = c.cast(pointer, c.POINTER(c.POINTER(P)))[0]
    native = c.WINFUNCTYPE(result, P, *arguments)(table[slot])

    def call(*values):
        return native(pointer, *values)

    return call


@contextmanager
def _release(pointer):
    try:
        yield pointer
    finally:
        _method(pointer, 2, U32)()


def _property(store, key):
    value = PropertyVariant()
    read = _method(store, 5, HR, c.POINTER(PropertyKey), c.POINTER(PropertyVariant))
    try:
        if read(c.byref(key), c.byref(value)) < 0:
            return None
        if value.kind == 31 and value.data.string:  # VT_LPWSTR
            return c.wstring_at(value.data.string)
        if value.kind == 19:  # VT_UI4
            return value.data.value
        return None
    finally:
        _ole().PropVariantClear(c.byref(value))


def _endpoint_id(device):
    name = P()
    _check(_method(device, 5, HR, c.POINTER(P))(c.byref(name)), 'Identifikátor výstupu není dostupný.')
    try:
        return c.wstring_at(name)
    finally:
        _ole().CoTaskMemFree(name)


def _endpoint_metadata(device):
    endpoint_id = _endpoint_id(device)
    store = P()
    _check(_method(device, 4, HR, U32, c.POINTER(P))(0, c.byref(store)),
           'Vlastnosti zvukového zařízení nelze načíst.')
    with _release(store):
        label = _property(store, FRIENDLY_NAME)
        interface = _property(store, INTERFACE_NAME)
        form = _property(store, FORM_FACTOR)
    return endpoint_id, label if isinstance(label, str) else endpoint_id, (
        interface.casefold() if isinstance(interface, str) else ''
    ), form


def _cable(label, interface, prefix):
    name = label.casefold()
    return (name == prefix or name.startswith(prefix + ' (')) and CABLE_PROVIDER in f'{name} {interface}'


class Connection:
    @contextmanager
    def open(self):
        ole = _ole()
        _check(ole.CoInitializeEx(None, 2), 'Místní zvukovou relaci Windows nelze inicializovat.', PulseUnavailable)
        try:
            enumerator = P()
            _check(ole.CoCreateInstance(c.byref(DEVICE_CLASS), None, CLSCTX_ALL, c.byref(DEVICE_ENUMERATOR),
                                        c.byref(enumerator)), 'Zvuková zařízení Windows nejsou dostupná.',
                   PulseUnavailable)
            with _release(enumerator):
                self.enumerator = enumerator
                yield self
        finally:
            ole.CoUninitialize()

    def _endpoints(self, flow):
        collection = P()
        _check(_method(self.enumerator, 3, HR, c.c_int, U32, c.POINTER(P))(
            flow, DEVICE_STATE_ACTIVE, c.byref(collection)), 'Zvuková zařízení Windows nelze načíst.', PulseUnavailable)
        with _release(collection):
            count = U32()
            _check(_method(collection, 3, HR, c.POINTER(U32))(c.byref(count)), 'Počet výstupů nelze načíst.')
            item = _method(collection, 4, HR, U32, c.POINTER(P))
            for index in range(count.value):
                device = P()
                if item(index, c.byref(device)) >= 0:
                    with _release(device):
                        yield _endpoint_metadata(device)

    def sinks(self):
        captures = sorted(label for _, label, interface, _ in self._endpoints(CAPTURE)
                          if _cable(label, interface, CABLE_OUTPUT))
        result = []
        for endpoint_id, label, interface, form in self._endpoints(RENDER):
            cable = _cable(label, interface, CABLE_INPUT)
            # Form factors describing playback hardware rather than software I/O.
            hardware = form in PLAYBACK_FORM_FACTORS and CABLE_PROVIDER not in f'{label.casefold()} {interface}'
            result.append(Sink(endpoint_id, label, 0, captures[0] if cable and len(captures) == 1 else '',
                               hardware, CABLE_OWNER if cable else ''))
        return result

    def _check_cable_default(self, sink):
        get_default = _method(self.enumerator, 4, HR, c.c_int, c.c_int, c.POINTER(P))
        # eConsole, eMultimedia and eCommunications can have distinct defaults.
        for role in range(3):
            endpoint = P()
            result = get_default(RENDER, role, c.byref(endpoint))
            if result & 0xFFFFFFFF == 0x80070490:  # HRESULT_FROM_WIN32(ERROR_NOT_FOUND)
                continue
            _check(result, 'Výchozí výstup Windows nelze ověřit.')
            with _release(endpoint):
                if _endpoint_id(endpoint) == sink.name:
                    raise PulseError('CABLE Input je výchozí výstup Windows. Nastavte jiný systémový výstup.')

    @contextmanager
    def playback(self, sink, *, monitoring=False):
        if sink.owner == CABLE_OWNER:
            if not sink.monitor:
                raise PulseError('Systém Windows nemá aktivní vstup CABLE Output pro OBS.')
            self._check_cable_default(sink)
        endpoint = P()
        _check(_method(self.enumerator, 5, HR, c.c_wchar_p, c.POINTER(P))(sink.name, c.byref(endpoint)),
               'Vybraný zvukový výstup byl odpojen.')
        with _release(endpoint):
            client = P()
            _check(_method(endpoint, 3, HR, c.POINTER(GUID), U32, P, c.POINTER(P))(
                c.byref(AUDIO_CLIENT), CLSCTX_ALL, None, c.byref(client)), 'Vybraný zvukový výstup nelze otevřít.')
            with _release(client):
                initialize = _method(client, 3, HR, c.c_int, U32, c.c_int64, c.c_int64, c.POINTER(WaveFormat), P)
                _check(initialize(0, CONVERT_PCM, 1_200_000, 0, c.byref(STEREO_PCM), None),
                       'Výstup Windows odmítl formát stereo PCM.')
                render = P()
                _check(_method(client, 14, HR, c.POINTER(GUID), c.POINTER(P))(
                    c.byref(RENDER_CLIENT), c.byref(render)), 'Přehrávací buffer Windows není dostupný.')
                with _release(render):
                    output = Playback(sink, client, render, monitoring=monitoring)
                    try:
                        yield output
                    finally:
                        output.close()


class Playback:
    def __init__(self, sink, client, render, *, monitoring):
        self.sink = sink
        self.started = False
        self.submitted = 0
        self.prebuffer = PCM_RATE // (100 if monitoring else 25)
        count = U32()
        _check(_method(client, 4, HR, c.POINTER(U32))(c.byref(count)), 'Velikost bufferu Windows nelze načíst.')
        self.capacity = count.value
        self._padding = _method(client, 6, HR, c.POINTER(U32))
        self._start = _method(client, 10, HR)
        self._stop = _method(client, 11, HR)
        self._buffer = _method(render, 3, HR, U32, c.POINTER(P))
        self._commit = _method(render, 4, HR, U32, U32)

    def padding(self):
        count = U32()
        _check(self._padding(c.byref(count)), 'Vybraný výstup Windows už není dostupný.')
        return count.value

    def start(self):
        if not self.started:
            _check(self._start(), 'Přehrávání na vybraném výstupu nelze spustit.')
            self.started = True

    def close(self):
        if self.started:
            self._stop()

    def write(self, pcm: bytes):
        if len(pcm) % FRAME_BYTES:
            raise ValueError('PCM musí obsahovat celé stereo snímky s16le.')
        offset = 0
        while offset < len(pcm):
            deadline = time.monotonic() + WAIT_SECONDS
            while not (count := min((len(pcm) - offset) // FRAME_BYTES, max(0, self.capacity - self.padding()))):
                if time.monotonic() >= deadline:
                    raise PulseError('Výstup Windows včas nepřijal zvuk.')
                time.sleep(.004)
            data = P()
            _check(self._buffer(count, c.byref(data)), 'Přehrávací buffer Windows nelze otevřít.')
            end = offset + count * FRAME_BYTES
            c.memmove(data, pcm[offset:end], end - offset)
            _check(self._commit(count, 0), 'Zvuk nelze zapsat do vybraného výstupu Windows.')
            offset = end
            self.submitted += count
            if self.submitted >= min(self.prebuffer, self.capacity):
                self.start()

    def played_seconds(self):
        return max(0, self.submitted - self.padding()) / PCM_RATE

    def drain(self, *, cancelled=None):
        if not self.submitted or (cancelled is not None and cancelled()):
            return
        self.start()
        deadline = time.monotonic() + WAIT_SECONDS
        while self.padding():
            if cancelled is not None and cancelled():
                return
            if time.monotonic() >= deadline:
                raise PulseError('Výstup Windows přehrání nedokončil.')
            time.sleep(.004)
