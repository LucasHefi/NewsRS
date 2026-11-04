import struct
import threading

import pytest

from newsrs.sandbox_live_mix import FADE_FRAMES, LiveEffectMix
from newsrs.sandbox_hls_bridge import HlsServer


def pcm(frames):
    return b''.join(struct.pack('<hh', left, right) for left, right in frames)


def values(data):
    return list(struct.iter_unpack('<hh', data))


@pytest.mark.parametrize('latency', [0, 1, 513, 4801, 480000])
def test_dry_path_keeps_reported_latency_across_unequal_blocks(latency):
    mixer = LiveEffectMix(latency)
    frames = [(n % 30000, -(n % 30000)) for n in range(6000)]
    observed = []
    for start, end in ((0, 17), (17, 529), (529, 5329), (5329, 6000)):
        raw = pcm(frames[start:end])
        out, _ = mixer.process(raw, bytes(len(raw)), True)
        observed.extend(values(out))
    # Crossfade is complete after 480 frames. Beyond it, the dry path must be
    # exactly the source delayed by the declared number of frames.
    expected = [(0, 0)] * min(latency, len(frames)) + frames[:max(0, len(frames) - latency)]
    assert observed[FADE_FRAMES:] == expected[FADE_FRAMES:]


def test_switch_ramps_in_both_directions_without_changing_channel_order():
    mixer = LiveEffectMix(0)
    dry = pcm([(1000, -500)] * 600)
    wet = pcm([(3000, -1500)] * 600)
    mixed, complete = mixer.process(dry, wet, True)
    samples = values(mixed)
    assert complete and samples[FADE_FRAMES - 1:] == [(1000, -500)] * (600 - FADE_FRAMES + 1)
    assert samples[0][0] < 3000 and samples[0][1] > -1500
    assert all(samples[i][0] >= samples[i + 1][0] and samples[i][1] <= samples[i + 1][1] for i in range(FADE_FRAMES - 1))
    first, complete = mixer.process(dry[:400 * 4], wet[:400 * 4], False)
    assert not complete
    second, complete = mixer.process(dry[400 * 4:], wet[400 * 4:], False)
    assert complete and values(second)[FADE_FRAMES - 400 - 1:] == [(3000, -1500)] * (600 - FADE_FRAMES + 1)
    assert values(first)[0][0] > 1000


def test_new_instance_can_resume_bypassed_without_exposing_wet_output():
    mixer = LiveEffectMix(0, bypassed=True)
    dry = pcm([(1000, -500)] * 100)
    wet = pcm([(3000, -1500)] * 100)
    mixed, complete = mixer.process(dry, wet, True)
    assert complete and mixed == dry


def test_failure_fades_to_delayed_dry_without_losing_frames_or_reusing_wet():
    mixer = LiveEffectMix(513)
    source = [(1000, -500)] * 1400
    wet = [(3000, -1500)] * 700
    assert mixer.process(pcm(source[:700]), pcm(wet), False)[0] == pcm(wet)
    first = values(mixer.fallback(pcm(source[700:900])))
    second = values(mixer.fallback(pcm(source[900:])))
    joined = first + second
    assert joined[0][0] < 3000 and joined[0][1] > -1500
    assert joined[FADE_FRAMES - 1:] == [(1000, -500)] * (700 - FADE_FRAMES + 1)
    assert all(joined[i][0] >= joined[i + 1][0] and joined[i][1] <= joined[i + 1][1] for i in range(FADE_FRAMES - 1))
    with pytest.raises(ValueError): mixer.process(pcm([(1, -1)]), pcm([(2, -2)]), False)


def test_failure_while_already_bypassed_keeps_dry_path_continuous():
    mixer = LiveEffectMix(0, bypassed=True)
    source = pcm([(1000, -1000)] * 20)
    assert mixer.process(source, bytes(len(source)), True)[0] == source
    assert mixer.fallback(source) == source


@pytest.mark.parametrize('latency', [0, 1, 513, 1500])
def test_matching_delayed_wet_and_dry_stay_exact_during_switches(latency):
    frames = [(n % 20000 - 10000, 10000 - n % 20000) for n in range(1600)]
    aligned = [(0, 0)] * latency + frames[:len(frames) - latency] if latency else frames
    mixer = LiveEffectMix(latency)
    out = []
    for start, end, bypass in ((0, 17, False), (17, 496, True), (496, 497, True),
                               (497, 1009, False), (1009, 1600, False)):
        block, _ = mixer.process(pcm(frames[start:end]), pcm(aligned[start:end]), bypass)
        out.extend(values(block))
    assert out == aligned


@pytest.mark.parametrize('latency', [-1, 480001, True, 1.0])
def test_invalid_latency_is_rejected(latency):
    with pytest.raises(ValueError): LiveEffectMix(latency)


@pytest.mark.parametrize('dry,wet,bypass', [(b'', b'', True), (bytes(3), bytes(3), True),
                                           (bytes(4), bytes(8), True), (bytes(4), bytes(4), 1)])
def test_invalid_blocks_cannot_be_mixed(dry, wet, bypass):
    with pytest.raises(ValueError): LiveEffectMix(0).process(dry, wet, bypass)


def test_bypass_command_is_bound_to_one_active_effect_session():
    server = HlsServer.__new__(HlsServer)
    server.live_lock = threading.Lock(); server.stopping = threading.Event()
    server.live_done = threading.Event(); server.live_session = None
    server.live_playback_id = None; server.live_skip_pending = False
    token = server.begin_live()
    assert server.activate_live_effect(token, 513)
    first = server.effect_control_snapshot()['session_id']
    assert server.request_effect_bypass(first, True) == {'state':'accepted'}
    assert server.effect_control_snapshot()['pending'] is True
    assert server.request_effect_bypass(first, False) == {'state':'changed'}
    assert server.effect_target(token) is True
    server.finish_effect_transition(token, True)
    assert server.effect_control_snapshot()['bypassed'] is True
    assert server.request_effect_bypass(first, True) == {'state':'unchanged'}
    server.end_live(token)
    token = server.begin_live()
    assert server.activate_live_effect(token, 513)
    assert server.effect_control_snapshot()['session_id'] != first
    assert server.request_effect_bypass(first, False) == {'state':'changed'}
    assert server.effect_target(token) is False


def test_effect_reset_preserves_an_accepted_switch_and_retires_old_session():
    server = HlsServer.__new__(HlsServer)
    server.live_lock = threading.Lock(); server.stopping = threading.Event()
    server.live_done = threading.Event(); server.live_session = None
    server.live_playback_id = None; server.live_skip_pending = False
    token = server.begin_live()
    assert server.activate_live_effect(token, 513)
    old = server.effect_control_snapshot()['session_id']
    assert server.request_effect_bypass(old, True) == {'state':'accepted'}
    desired = server.begin_effect_reset(token, 513, 0)
    assert desired is True and server.effect_control_snapshot() == {'state':'inactive'}
    assert server.request_effect_bypass(old, False) == {'state':'changed'}
    assert server.activate_live_effect(token, 513, bypassed=desired)
    new = server.effect_control_snapshot()
    assert new['session_id'] != old and new['bypassed'] is True and new['pending'] is False
