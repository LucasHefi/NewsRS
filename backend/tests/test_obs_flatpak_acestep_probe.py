"""Ownership checks for the opt-in synthetic concurrency probe."""
import importlib.util
import math
from pathlib import Path
import sys
import subprocess
from types import SimpleNamespace


PROBES=Path(__file__).resolve().parents[2]/'tools'/'probes'
sys.path.insert(0,str(PROBES))
try:
    spec=importlib.util.spec_from_file_location('obs_flatpak_acestep_concurrency',PROBES/'obs_flatpak_acestep_concurrency.py')
    probe=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    obs_spec=importlib.util.spec_from_file_location('obs_nvenc_isolation',PROBES/'obs_nvenc_isolation.py')
    obs_probe=importlib.util.module_from_spec(obs_spec)
    obs_spec.loader.exec_module(obs_probe)
finally:
    sys.path.remove(str(PROBES))


def test_driver_search_reads_only_own_descendant_command_lines(monkeypatch):
    monkeypatch.setattr(probe,'processes',lambda:{1:(0,'python'),10:(1,'python'),11:(10,'python3'),20:(1,'python3')})
    read=[]

    class FakePath:
        def __init__(self,value):self.value=str(value)
        def __truediv__(self,other):return FakePath(self.value+'/'+str(other))
        def read_bytes(self):
            read.append(self.value)
            return b'python\0/newsrs-driver.py\0' if '/11/' in self.value else b'python\0other.py\0'

    monkeypatch.setattr(probe,'Path',FakePath)
    assert probe.own_ace_pid(10)==11
    assert read==['/proc/10/cmdline','/proc/11/cmdline']


def test_gpu_memory_excludes_other_processes_and_invalid_sentinel(monkeypatch):
    monkeypatch.setattr(probe,'own_ace_pid',lambda parent:11)
    monkeypatch.setattr(probe.os,'pidfd_open',lambda pid:55)
    monkeypatch.setattr(probe.os,'close',lambda fd:None)
    monkeypatch.setattr(probe.select,'select',lambda *args:([],[],[]))
    nvml=SimpleNamespace(
        nvmlDeviceGetComputeRunningProcesses=lambda gpu:[SimpleNamespace(pid=20,usedGpuMemory=9000),
                                                        SimpleNamespace(pid=11,usedGpuMemory=2**64-1)],
        nvmlDeviceGetGraphicsRunningProcesses=lambda gpu:[SimpleNamespace(pid=11,usedGpuMemory=1234)])
    assert probe.own_gpu_memory(nvml,object(),10)==1234


def test_exited_driver_is_not_attributed_to_reused_pid(monkeypatch):
    monkeypatch.setattr(probe,'own_ace_pid',lambda parent:11)
    monkeypatch.setattr(probe.os,'pidfd_open',lambda pid:55)
    monkeypatch.setattr(probe.os,'close',lambda fd:None)
    monkeypatch.setattr(probe.select,'select',lambda *args:([55],[],[]))
    assert probe.own_gpu_memory(object(),object(),10) is None


def test_obs_rejects_untrusted_ready_directory_before_launch(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES/'obs_nvenc_isolation.py'), '--run-synthetic-nvenc',
                             '--ready-directory', str(tmp_path)], capture_output=True, text=True, timeout=10)
    assert result.returncode != 0 and 'Ready directory must be' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_audio_windows_detect_silence_wrong_tone_and_incomplete_recording():
    namespace={}
    exec(obs_probe.WINDOW_ANALYSIS,namespace)
    measure=namespace['measure_tone_windows']
    rate=48000
    samples=[0.2*math.sin(2*math.pi*440*i/rate) for i in range(4*rate)]
    samples[int(2.5*rate):int(2.55*rate)]=[0.0]*(rate//20)
    samples[3*rate:3*rate+rate//20]=[0.2*math.sin(2*math.pi*660*i/rate) for i in range(rate//20)]
    result=measure(samples,rate,4)
    assert result['windows']==40 and result['covers_requested_interval']
    assert result['quiet_windows']==1 and result['tone_ratio_below_10']==2
    assert result['nonfinite_windows']==0
    samples[2*rate]=float('nan')
    assert measure(samples,rate,4)['nonfinite_windows']==1
    incomplete=measure(samples[:3*rate],rate,4)
    assert incomplete['windows']==20 and not incomplete['covers_requested_interval']
