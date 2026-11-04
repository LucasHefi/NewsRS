"""Latency-aligned wet/dry switch for one 48 kHz stereo PCM session."""
import struct

FADE_FRAMES = 480  # Ten milliseconds at 48 kHz; not a loudness guarantee.
MAX_LATENCY_FRAMES = 480000


class LiveEffectMix:
    """Keep the dry path delayed while the effect continues to run.

    The caller processes every block through the effect even while bypassed.
    A failed effect can use the retained dry path only if the caller has
    explicitly enabled that recovery policy.
    """
    def __init__(self, latency_frames, *, bypassed=False):
        if type(latency_frames) is not int or not 0 <= latency_frames <= MAX_LATENCY_FRAMES or type(bypassed) is not bool:
            raise ValueError('invalid effect latency')
        self._delay = bytearray(latency_frames * 4)
        self._position = 0
        self._wet = 0 if bypassed else FADE_FRAMES
        self._last_output = (0, 0)
        self._fallback_anchor = None
        self._fallback_position = 0

    def _aligned_dry(self, dry):
        if self._delay:
            aligned = bytearray(len(dry))
            offset = 0
            while offset < len(dry):
                size = min(len(dry) - offset, len(self._delay) - self._position)
                aligned[offset:offset + size] = self._delay[self._position:self._position + size]
                self._delay[self._position:self._position + size] = dry[offset:offset + size]
                self._position = (self._position + size) % len(self._delay)
                offset += size
            return bytes(aligned)
        return dry

    def process(self, dry, wet, bypassed):
        if (self._fallback_anchor is not None or not isinstance(dry, bytes) or not isinstance(wet, bytes) or not dry
                or len(dry) != len(wet) or len(dry) % 4 or len(dry) > 4800 * 4 or type(bypassed) is not bool):
            raise ValueError('invalid stereo mix')
        dry = self._aligned_dry(dry)
        target = 0 if bypassed else FADE_FRAMES
        if self._wet == target:
            result = dry if bypassed else wet
            self._last_output = struct.unpack_from('<hh', result, len(result) - 4)
            return result, True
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
        self._last_output = struct.unpack_from('<hh', output, len(output) - 4)
        return bytes(output), self._wet == target

    def fallback(self, dry):
        """Continue the aligned dry signal after an effect-processing failure.

        A short ramp starts at the last emitted sample; it reduces a sudden
        jump but does not guarantee an inaudible transition.
        """
        if not isinstance(dry, bytes) or not dry or len(dry) % 4 or len(dry) > 4800 * 4:
            raise ValueError('invalid stereo mix')
        dry = self._aligned_dry(dry)
        if self._fallback_anchor is None:
            self._fallback_anchor = self._last_output
            self._fallback_position = FADE_FRAMES if self._wet == 0 else 0
        output = bytearray(dry)
        offset = 0
        while offset < len(dry) and self._fallback_position < FADE_FRAMES:
            self._fallback_position += 1
            left, right = struct.unpack_from('<hh', dry, offset)
            weight = self._fallback_position
            previous = FADE_FRAMES - weight
            struct.pack_into('<hh', output, offset,
                round((self._fallback_anchor[0] * previous + left * weight) / FADE_FRAMES),
                round((self._fallback_anchor[1] * previous + right * weight) / FADE_FRAMES))
            offset += 4
        self._last_output = struct.unpack_from('<hh', output, len(output) - 4)
        return bytes(output)
