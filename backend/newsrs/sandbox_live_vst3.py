"""Private, bounded PCM channel between the live bridge and a VST3 worker.

Only an inherited socket may carry this protocol. The network listener never
gets to select an operation, path, or plugin. A lost reply makes the channel
unusable: a block might already have advanced the effect's internal state.
"""
import socket
import struct

MAX_PCM = 4800 * 4
MAX_PACKET = MAX_PCM + 16


class LiveEffectError(Exception):
    pass


class LiveEffectClient:
    def __init__(self, channel):
        self.channel = channel
        self.active = False
        self.latency_frames = None
        self.clipped_samples = 0
        self._processed_samples = 0

    def abort(self):
        channel, self.channel = self.channel, None
        self.active = False
        if channel is not None:
            try:
                channel.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            channel.close()

    def _request(self, request, timeout):
        if self.channel is None:
            raise LiveEffectError('Kanál efektu není dostupný.')
        try:
            self.channel.settimeout(timeout)
            if self.channel.send(request) != len(request):
                raise OSError('short packet')
            data, _, flags, _ = self.channel.recvmsg(MAX_PACKET)
            if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or not data:
                raise OSError('invalid packet')
            return data
        except (OSError, ValueError):
            self.abort()
            raise LiveEffectError('Kanál efektu neodpověděl.') from None

    def begin(self):
        if self.active:
            raise LiveEffectError('Efekt již běží.')
        response = self._request(b'B', 60)
        if len(response) != 5 or response[:1] != b'B':
            self.abort()
            raise LiveEffectError('Efekt se nepodařilo připravit.')
        self.latency_frames = struct.unpack('<I', response[1:])[0]
        if self.latency_frames > 480000:
            self.abort()
            raise LiveEffectError('Efekt vrátil neplatnou latenci.')
        self.clipped_samples = 0
        self._processed_samples = 0
        self.active = True

    def process(self, pcm):
        if not self.active or not isinstance(pcm, bytes) or not pcm or len(pcm) > MAX_PCM or len(pcm) % 4:
            raise LiveEffectError('Neplatný blok zvuku nebo stav efektu.')
        response = self._request(b'P' + pcm, 1)
        if len(response) != len(pcm) + 9 or response[:1] != b'P':
            self.abort()
            raise LiveEffectError('Efekt vrátil neúplný blok.')
        clipped = struct.unpack('<Q', response[1:9])[0]
        self._processed_samples += len(pcm) // 2
        if clipped < self.clipped_samples or clipped > self._processed_samples:
            self.abort()
            raise LiveEffectError('Efekt vrátil neplatný stav přebuzení.')
        self.clipped_samples = clipped
        return response[9:]

    def end(self):
        if not self.active:
            return
        response = self._request(b'E', 6)
        if response != b'E':
            self.abort()
            raise LiveEffectError('Efekt se nepodařilo ukončit.')
        self.active = False
