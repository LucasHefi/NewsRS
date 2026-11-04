"""Latency-aligned wet/dry switch for one 48 kHz stereo PCM session."""
import struct

FADE_FRAMES = 480  # Ten milliseconds at 48 kHz; not a loudness guarantee.
MAX_LATENCY_FRAMES = 480000


class LiveEffectMix:
    """Keep the dry path delayed while the effect continues to run.

    The caller processes every block through the effect even while bypassed.
    A missing/invalid wet block must therefore still fail the stream closed.
    """
    def __init__(self, latency_frames, *, bypassed=False):
        if type(latency_frames) is not int or not 0 <= latency_frames <= MAX_LATENCY_FRAMES or type(bypassed) is not bool:
            raise ValueError('invalid effect latency')
        self._delay = bytearray(latency_frames * 4)
        self._position = 0
        self._wet = 0 if bypassed else FADE_FRAMES

    def process(self, dry, wet, bypassed):
        if (not isinstance(dry, bytes) or not isinstance(wet, bytes) or not dry
                or len(dry) != len(wet) or len(dry) % 4 or len(dry) > 4800 * 4 or type(bypassed) is not bool):
            raise ValueError('invalid stereo mix')
        if self._delay:
            aligned = bytearray(len(dry))
            offset = 0
            while offset < len(dry):
                size = min(len(dry) - offset, len(self._delay) - self._position)
                aligned[offset:offset + size] = self._delay[self._position:self._position + size]
                self._delay[self._position:self._position + size] = dry[offset:offset + size]
                self._position = (self._position + size) % len(self._delay)
                offset += size
            dry = bytes(aligned)
        target = 0 if bypassed else FADE_FRAMES
        if self._wet == target:
            return (dry if bypassed else wet), True
        output = bytearray(len(dry)); offset = 0
        while offset < len(dry) and self._wet != target:
            self._wet += 1 if self._wet < target else -1
            left_dry, right_dry = struct.unpack_from('<hh', dry, offset)
            left_wet, right_wet = struct.unpack_from('<hh', wet, offset)
            inverse = FADE_FRAMES - self._wet
            left = round((left_dry * inverse + left_wet * self._wet) / FADE_FRAMES)
            right = round((right_dry * inverse + right_wet * self._wet) / FADE_FRAMES)
            struct.pack_into('<hh', output, offset, left, right)
            offset += 4
        output[offset:] = (dry if bypassed else wet)[offset:]
        return bytes(output), self._wet == target
