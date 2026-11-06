"""Exercise the internal Python Windows VST3 adapter with disposable fixtures."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
from check import classes, invoke


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 5):
        raise SystemExit('Run only with freshly built fixtures on a disposable Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    paths = [Path(value).resolve(strict=True) for value in sys.argv[1:]]
    names = ['newsrs_vst3_host.exe', 'newsrs_vst3_realtime_fixture.dll',
             'newsrs_vst3_crash_fixture.dll', 'newsrs_vst3_stall_fixture.dll']
    if any(not path.is_relative_to(runner) or path.name != name for path, name in zip(paths, names)):
        raise SystemExit('Unexpected fixture path.')
    from newsrs.windows_yue_inputs import ExpectedInput, InputError
    from newsrs.windows_vst3_process import WindowsVst3Process
    from newsrs.windows_live_vst3 import WindowsLiveEffect, LiveEffectError
    from newsrs.windows_vst3_scan import scan_classes
    from newsrs.vst3_live_pcm import Vst3LivePCM
    from newsrs.vst3_process import Vst3Error
    def expected(path):
        with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        return ExpectedInput(path, path.stat().st_size, digest)
    host, healthy, crash, stall = map(expected, paths)
    listing = invoke(paths[0], paths[1], '--list')
    if listing.returncode: raise RuntimeError('Cannot inspect synthetic effect')
    class_id = classes(listing.stdout)['Synthetic fixed delay']
    scanned = scan_classes(host, healthy)
    if not any(item['name'] == 'Synthetic fixed delay' and item['class_id'] == class_id for item in scanned):
        raise RuntimeError('Bounded Windows class scan missed the synthetic effect')
    try: scan_classes(host, ExpectedInput(healthy.path, healthy.size, '0'*64))
    except InputError: pass
    else: raise RuntimeError('Windows class scan accepted a changed plugin')
    print(json.dumps({'windows_bounded_synthetic_class_scan':True}), flush=True)
    pcm = struct.pack('<hh', 8192, -16384) * 1536
    with Vst3LivePCM(host, healthy, class_id, _effect_factory=WindowsVst3Process,
                     block_timeout=1, chunk_timeout=1) as effect:
        if effect.latency_frames != 513: raise RuntimeError('Wrong effect latency')
        output = effect.process(pcm)
        if output != b'\0' * (513 * 4) + pcm[:(1536 - 513) * 4]:
            raise RuntimeError('Synthetic stereo output differs')
    live = WindowsLiveEffect(host, healthy, class_id)
    live.begin()
    if live.latency_frames != 513 or live.process(pcm) != b'\0' * (513 * 4) + pcm[:(1536 - 513) * 4]:
        raise RuntimeError('Bridge-compatible live interface output differs')
    live.end(); live.begin()
    if live.process(pcm[:512*4]) != bytes(512*4): raise RuntimeError('Effect did not restart cleanly')
    live.end()
    broken_live = WindowsLiveEffect(host, crash, class_id)
    broken_live.begin(); broken_live.process(pcm[:512*4])
    try: broken_live.process(pcm[:512*4])
    except LiveEffectError: pass
    else: raise RuntimeError('Bridge-compatible interface accepted failed effect')
    broken_live.end()
    try: broken_live.begin()
    except LiveEffectError: pass
    else: raise RuntimeError('Bridge-compatible interface reused a failed session')
    wrong = ExpectedInput(healthy.path, healthy.size, '0' * 64)
    try: WindowsVst3Process(host, wrong, class_id)
    except InputError: pass
    else: raise RuntimeError('Changed plugin identity was accepted')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    for broken in (crash, stall):
        effect = Vst3LivePCM(host, broken, class_id, _effect_factory=WindowsVst3Process,
                             block_timeout=.5, chunk_timeout=.8)
        tracked = kernel.OpenProcess(0x00100000, False, effect.effect._native_pid)
        if not tracked: raise RuntimeError('Cannot independently track native host')
        try:
            if effect.process(pcm[:512*4]) != bytes(512*4): raise RuntimeError('Unexpected first block')
            started = time.monotonic()
            try: effect.process(pcm[:512*4])
            except Vst3Error: pass
            else: raise RuntimeError('Effect failure was accepted')
            if time.monotonic() - started > 10: raise RuntimeError('Effect failure did not stop promptly')
            if not effect.failed or effect.effect._process is not None: raise RuntimeError('Failed process remains active')
            if effect.effect.termination_confirmed is not True or kernel.WaitForSingleObject(tracked, 0) != 0:
                raise RuntimeError('Native host termination was not independently confirmed')
        finally:
            effect.close(graceful=False)
            kernel.CloseHandle(tracked)
    print(json.dumps({'ok':True, 'trusted_test_binaries_only':True, 'stereo_frames':1536,
        'latency_frames':513, 'exact_output':True, 'wrong_digest_refused':True,
        'crash_and_stall_stopped':True, 'native_host_termination_confirmed':True,
        'bridge_interface_output_and_restart':True, 'bridge_interface_failure_is_terminal':True,
        'native_code_isolation':False,
        'public_audio_bridge_tested':False}), flush=True)


if __name__ == '__main__': main()
