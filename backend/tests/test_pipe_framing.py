import io
import struct

import pytest

from newsrs.pipe_framing import FrameError, MAX_FRAME_BYTES, read_frame, write_frame


def test_consecutive_frames_survive_fragmented_reads_and_writes():
    wire = io.BytesIO()
    def fragment_write(data):
        return wire.write(data[:3])
    write_frame(fragment_write, {'message': 'Příliš žluťoučký', 'count': 1})
    write_frame(fragment_write, {'next': True})
    wire.seek(0)
    def fragment_read(size):
        return wire.read(min(size, 2))
    assert read_frame(fragment_read) == {'message': 'Příliš žluťoučký', 'count': 1}
    assert read_frame(fragment_read) == {'next': True}
    with pytest.raises(FrameError):
        read_frame(fragment_read)


@pytest.mark.parametrize('wire', [
    b'\x00\x00', struct.pack('!I', 0), struct.pack('!I', MAX_FRAME_BYTES + 1),
    struct.pack('!I', 10) + b'{}', struct.pack('!I', 2) + b'[]',
    struct.pack('!I', 3) + b'\xff{}',
    struct.pack('!I', 13) + b'{"x":1,"x":2}',
    struct.pack('!I', 9) + b'{"x":NaN}',
    struct.pack('!I', 11) + b'{"x":1e999}',
])
def test_rejects_malformed_ambiguous_or_truncated_frames(wire):
    with pytest.raises(FrameError):
        read_frame(io.BytesIO(wire).read)


def test_rejects_oversized_or_unwritable_frames():
    with pytest.raises(FrameError):
        write_frame(lambda data: len(data), {'value': 'x' * MAX_FRAME_BYTES})
    with pytest.raises(FrameError):
        write_frame(lambda data: 0, {'value': 1})
    with pytest.raises(FrameError):
        write_frame(lambda data: len(data), {'value': float('nan')})
