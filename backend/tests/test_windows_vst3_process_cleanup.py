"""Cleanup semantics without starting native code or requiring Windows."""
import threading

import pytest

from newsrs import windows_vst3_process as vst


@pytest.mark.parametrize('wait_result,confirmed', [(0, True), (0x102, False), (0xffffffff, False)])
def test_verified_inputs_are_released_only_after_native_exit(wait_result, confirmed):
    events = []
    class Stack:
        def close(self): events.append('files_released')
    class Job:
        def close(self): events.append('job_closed')
    class Process:
        stdin = stdout = None
        def wait(self, timeout): events.append('launcher_waited')
    class Kernel:
        def WaitForSingleObject(self, _handle, _timeout):
            events.append('native_waited'); return wait_result
        def CloseHandle(self, _handle): events.append('native_handle_closed')
    process = vst.WindowsVst3Process.__new__(vst.WindowsVst3Process)
    process._lock = threading.RLock(); process._finished = False
    process._process = Process(); process._job = Job(); process._native = (Kernel(), 123)
    process._stack = Stack(); process._launch_attempted = True; process.termination_confirmed = None
    before = len(vst._unconfirmed_inputs)
    try:
        process.close(graceful=False)
        assert process.termination_confirmed is confirmed
        assert events[:3] == ['job_closed', 'launcher_waited', 'native_waited']
        if confirmed:
            assert events[3:] == ['native_handle_closed', 'files_released']
            assert len(vst._unconfirmed_inputs) == before
        else:
            assert 'files_released' not in events
            assert len(vst._unconfirmed_inputs) == before + 1
        process.close(graceful=False)
        assert len(vst._unconfirmed_inputs) == before + (0 if confirmed else 1)
    finally:
        del vst._unconfirmed_inputs[before:]
