import pytest

from newsrs.windows_live_vst3 import WindowsLiveEffect, LiveEffectError


class FakePCM:
    def __init__(self, *_args, **_kwargs):
        self.latency_frames = 513; self.clipped_samples = 0
        self.effect = type('Process', (), {'termination_confirmed': None})()
        self.fail = False; self.confirm = True

    def process(self, pcm):
        if self.fail: raise RuntimeError('synthetic failure')
        self.clipped_samples += 1
        return pcm

    def close(self, *, graceful=True):
        self.effect.termination_confirmed = self.confirm


def test_live_effect_interface_restarts_after_confirmed_end():
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=FakePCM)
    live.begin(); first = live._effect
    assert live.active and live.latency_frames == 513
    assert live.process(bytes(8)) == bytes(8) and live.clipped_samples == 1
    live.end(); assert not live.active and first.effect.termination_confirmed
    live.begin(); assert live.active and live._effect is not first and live.clipped_samples == 0
    live.end()


def test_failure_discards_block_and_refuses_restart():
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=FakePCM)
    live.begin(); failed = live._effect; failed.fail = True
    with pytest.raises(LiveEffectError): live.process(bytes(8))
    assert not live.active and live._effect is None
    assert failed.effect.termination_confirmed is True
    live.end()
    with pytest.raises(LiveEffectError): live.begin()


def test_processing_failure_with_unconfirmed_termination_is_terminal():
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=FakePCM)
    live.begin(); failed = live._effect; failed.fail = True; failed.confirm = False
    with pytest.raises(LiveEffectError): live.process(bytes(8))
    assert not live.active and live._effect is None
    assert failed.effect.termination_confirmed is False
    with pytest.raises(LiveEffectError): live.begin()


def test_unconfirmed_termination_refuses_restart():
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=FakePCM)
    live.begin(); live._effect.confirm = False
    with pytest.raises(LiveEffectError): live.end()
    with pytest.raises(LiveEffectError): live.begin()


def test_abort_is_terminal():
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=FakePCM)
    live.begin(); live.abort()
    assert not live.active
    with pytest.raises(LiveEffectError): live.begin()


def test_failed_initialization_closes_created_effect():
    class BrokenPCM(FakePCM):
        @property
        def latency_frames(self): raise RuntimeError('synthetic error')
        @latency_frames.setter
        def latency_frames(self, _value): pass
        def close(self, *, graceful=True):
            self.closed_gracefully = graceful
    created = []
    def factory(*args, **kwargs):
        value = BrokenPCM(*args, **kwargs); created.append(value); return value
    live = WindowsLiveEffect('host', 'plugin', 'class', _pcm_factory=factory)
    with pytest.raises(LiveEffectError): live.begin()
    assert created[0].closed_gracefully is False and live._effect is None
    with pytest.raises(LiveEffectError): live.begin()
