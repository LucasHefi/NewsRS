"""Linux-only helper for short-lived child processes tied to their parent."""
import ctypes
import os
import signal


def stop_when_parent_exits(expected_parent: int) -> None:
    if type(expected_parent) is not int or expected_parent < 1:
        raise ValueError('invalid parent')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        raise OSError(ctypes.get_errno(), 'prctl failed')
    # Close the race where the parent exited between spawn and prctl.
    if os.getppid() != expected_parent:
        raise RuntimeError('parent exited')
