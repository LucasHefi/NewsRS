"""A scan may outlive its immediate child by a small amount while pipes close."""
import os
import threading
import time

import pytest

from newsrs.vst3_process import Vst3Error, _await_clean_eof


def test_scan_waits_for_late_pipe_close():
    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    def close_later():
        time.sleep(.05)
        os.close(writer)
    thread = threading.Thread(target=close_later)
    thread.start()
    try:
        _await_clean_eof(reader, 1)
    finally:
        thread.join(timeout=1)
        os.close(reader)


def test_scan_rejects_trailing_bytes_and_unclosed_writer():
    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    try:
        os.write(writer, b'x')
        with pytest.raises(Vst3Error, match='neplatný seznam'):
            _await_clean_eof(reader, 1)
        with pytest.raises(Vst3Error, match='neukončil'):
            _await_clean_eof(reader, .05)
    finally:
        os.close(reader)
        os.close(writer)
