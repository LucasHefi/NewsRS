from array import array
from contextlib import contextmanager
from threading import Event

import pytest

from newsrs import linux_audio_monitor as audio
from newsrs.linux_pulse import PulseError, Sink


def test_monitor_never_targets_the_main_or_virtual_sink():
    main = Sink('newsrs_obs', 'OBS', 10, 'newsrs_obs.monitor', False, '')
    virtual = Sink('loop', 'Loop', 11, 'loop.monitor', False, '')
    card = Sink('usb', 'USB', 12, 'usb.monitor', True, '')
    devices = [main, virtual, card]
    assert audio.monitor_target(devices, 'usb', main.name) is card
    with pytest.raises(PulseError):
        audio.monitor_target(devices, 'usb', 'usb')
    with pytest.raises(PulseError):
        audio.monitor_target(devices, 'loop', main.name)


def test_gain_fade_and_drift_only_transform_the_copy():
    original = array('h', [1000, -1000] * 960).tobytes()
    adjusted = array('h', audio._render(original, 0, .4, -2))
    assert len(adjusted) == 2 * 958
    assert abs(adjusted[0]) <= 1
    assert adjusted[-2:] == array('h', [400, -400])
    assert array('h', original)[-2:] == array('h', [1000, -1000])
    assert audio._fade_tail(adjusted.tobytes())[-4:] == b'\0' * 4


def test_blocked_monitor_cannot_back_up_the_producer(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    branch = audio.Monitor()
    entered, release, closed = Event(), Event(), Event()

    class Device:
        def write(self, pcm):
            entered.set()
            assert release.wait(3)

        def drain(self):
            pass

    @contextmanager
    def open_target(selected, main):
        assert (selected, main) == ('usb', 'main')
        try:
            yield Device()
        finally:
            closed.set()

    monkeypatch.setattr(audio, '_open_target', open_target)
    prefs = audio.MonitorPrefs(selected='usb')
    branch.configure(prefs, True)
    restarted = audio.Monitor().view()
    assert restarted['selected'] == 'usb' and restarted['volume'] == 70
    assert restarted['enabled'] is False
    try:
        with branch.source('run', 'main') as publish:
            for _ in range(audio.PREROLL_BLOCKS):
                publish(b'\1\0\1\0' * 960)
            assert entered.wait(2)
            for index in range(100):
                publish(array('h', [index, -index] * 960).tobytes())
            assert len(branch.blocks) == audio.MAX_BLOCKS
            assert array('h', branch.blocks[-1])[0] == 99
            branch.configure(prefs, False)
            assert branch.view()['enabled'] is False
    finally:
        release.set()
    assert closed.wait(2)
    assert audio.Monitor().view()['enabled'] is False
