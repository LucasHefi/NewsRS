"""The real-OBS probe must fail closed before its opt-in and isolation checks."""
import importlib.util
import ast
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
import wave

import pytest


@pytest.fixture
def probe(monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_obs_hls_smoke.py'
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location('newsrs_flatpak_obs_hls_probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('enabled', [False, True])
def test_no_process_before_opt_in_and_correct_bundle_hash(probe, tmp_path, monkeypatch, enabled):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'unapproved')
    args = ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64]
    if enabled:
        args.append('--run-synthetic-recording')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_inner_refuses_missing_or_same_network_before_process(probe, monkeypatch):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(RuntimeError, match='guard'):
        probe.inner(SimpleNamespace(guard_port=0, parent_net=0))
    with pytest.raises(RuntimeError, match='namespace'):
        probe.inner(SimpleNamespace(guard_port=1234, parent_net=probe.os.stat('/proc/self/ns/net').st_ino))


def test_full_track_requires_generated_live_mode_before_any_process(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(), '--run-synthetic-recording', '--full-track'])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


@pytest.mark.parametrize('options', [
    ['--revoke-source-during-live'],
    ['--live-audio', '--revoke-source-during-live', '--skip'],
    ['--live-audio', '--revoke-source-during-live', '--repeat'],
    ['--revoke-source-skip'],
    ['--live-audio', '--revoke-source-skip', '--skip'],
    ['--live-audio', '--revoke-source-skip', '--visual'],
    ['--live-audio', '--revoke-source-control'],
    ['--live-audio', '--revoke-source-control', '--tone-long', '--revoke-source-during-live'],
    ['--live-audio', '--revoke-source-control', '--tone-long', '--visual'],
])
def test_revocation_scenarios_reject_incompatible_options_before_start(probe, tmp_path, monkeypatch, options):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256',
        hashlib.sha256(bundle.read_bytes()).hexdigest(), '--run-synthetic-recording', *options])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_overlay_stability_requires_video_stability_before_any_process(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256',
        hashlib.sha256(bundle.read_bytes()).hexdigest(), '--run-synthetic-recording', '--overlay-stability'])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_shared_dataset_requires_dedicated_direct_tmp_directory(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    unsafe = tmp_path / 'newsrs-shared-not-direct'; unsafe.mkdir(mode=0o700)
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
        '--run-synthetic-recording', '--shared-test-parent', str(unsafe), '--synthetic-acestep-root', '/synthetic'])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
    assert not list(unsafe.iterdir())


@pytest.mark.parametrize('options', [
    ['--soak-seconds','60'],
    ['--live-audio','--repeat','--soak-seconds','0'],
    ['--live-audio','--repeat','--soak-seconds','59'],
    ['--live-audio','--repeat','--soak-seconds','301'],
    ['--live-audio','--repeat','--soak-seconds','65'],
    ['--live-audio','--repeat','--soak-seconds','60','--visual','--slideshow'],
    ['--live-audio','--repeat','--soak-seconds','60','--vst2-product'],
])
def test_soak_guards_reject_unsupported_scenarios_before_start(probe,tmp_path,monkeypatch,options):
    bundle=tmp_path/'bundle.flatpak';bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys,'argv',['probe','--bundle',str(bundle),'--expected-sha256',hashlib.sha256(bundle.read_bytes()).hexdigest(),
                                    '--run-synthetic-recording',*options])
    monkeypatch.setattr(probe.subprocess,'run',lambda *_a,**_k:pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess,'Popen',lambda *_a,**_k:pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:probe.main()
    assert error.value.code==2


def test_new_generated_recording_requires_disposable_shared_data(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256',
        hashlib.sha256(bundle.read_bytes()).hexdigest(), '--run-synthetic-recording', '--record-new-generated'])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2


def test_soak_summary_includes_end_and_detects_missing_windows(probe):
    window=[1000,0,0,1000]
    good=[window[:] for _ in range(124)]
    summary=probe.summarize_soak(good,60)
    assert summary['from_seconds']==6 and summary['until_seconds']==60
    assert summary['tested_windows']==108 and summary['within_test_threshold']
    bad=[row[:] for row in good]
    for row in bad[113:117]:row[0]=0
    summary=probe.summarize_soak(bad,60)
    assert summary['mismatched_windows']==4 and summary['longest_mismatched_run_seconds']==2
    assert not summary['within_test_threshold'] and 58 in summary['mismatched_window_seconds']
    with pytest.raises(ValueError):probe.summarize_soak(good[:50],60)


def test_soak_experiment_is_bounded_and_compiles(probe):
    original=probe.OBS_EXPERIMENT.replace('   await asyncio.sleep(8)',
        "   await asyncio.sleep(2)\n   import urllib.request\n   await asyncio.sleep(12)",1)
    original=original.replace("  if not good:raise RuntimeError('stereo tones missing from recording')",
        "  if not good or not any(i>=18 for i in good):raise RuntimeError('repeat stereo tones missing from recording')",1)
    experiment=probe.add_soak_recording(original,60)
    compile(experiment,'<soak>','exec')
    assert 'range(6)' in experiment and 'timeout=130' in experiment and 'NEWSRS_SOAK_MARKER=True' in experiment
    for seconds in (59,65,310):
        with pytest.raises(ValueError):probe.add_soak_recording(original,seconds)


def test_visual_diagnostic_instrumentation_compiles(probe):
    original=probe.OBS_EXPERIMENT.replace('   await asyncio.sleep(8)',
        "   import urllib.request\n   await asyncio.sleep(12)",1)
    original=original.replace("'matching_stereo_windows':good,", "'visual_red_pixels':visual_red,'matching_stereo_windows':good,",1)
    instrumented=probe.add_visual_diagnostic(original,12345)
    compile(instrumented,'<visual diagnostic>','exec')
    assert 'range(18)' in instrumented and 'timeout=100' in instrumented
    with pytest.raises(ValueError):probe.add_visual_diagnostic(original,0)
    with pytest.raises(RuntimeError):probe.add_visual_diagnostic('pass',12345)


def test_visual_soak_instruments_live_and_recorded_frames(probe):
    original=probe.OBS_EXPERIMENT.replace('   await asyncio.sleep(8)',
        "   import urllib.request\n   await asyncio.sleep(12)",1)
    original=original.replace("  if not good:raise RuntimeError('stereo tones missing from recording')",
        "  if not good or not any(i>=18 for i in good):raise RuntimeError('repeat stereo tones missing from recording')",1)
    original=original.replace("'matching_stereo_windows':good,", "'visual_red_pixels':visual_red,'matching_stereo_windows':good,",1)
    instrumented=probe.add_soak_recording(original,300,12345)
    compile(instrumented,'<visual soak>','exec')
    assert 'for point in [6, 60, 120, 180, 240, 299]' in instrumented
    assert "'recorded_visual':recorded_visual" in instrumented
    assert "'title_reported':bool" in instrumented


def test_obs_child_keeps_experiment_as_final_argument(probe):
    # The separate VST3 probe modifies the final program argument before launch.
    source=Path(probe.__file__).read_text()
    tree=ast.parse(source)
    commands=[]
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and node.args and isinstance(node.args[0],ast.List):
            items=node.args[0].elts
            if any(isinstance(item,ast.Name) and item.id=='OBS_CHILD' for item in items):
                commands.append(items[-1])
    assert len(commands)==2
    assert any(isinstance(item,ast.Name) and item.id=='experiment' for item in commands)
    assert any(isinstance(item,ast.Constant) and item.value=='__default__' for item in commands)
    compile(probe.OBS_CHILD,'<obs-child>','exec')


@pytest.mark.parametrize('options', [[], ['--live-audio'], ['--live-audio','--manual-skip','--manual-skip-after','1'],
                                     ['--live-audio','--manual-skip','--manual-skip-after','6']])
def test_custom_skip_delay_is_bounded_and_requires_explicit_skip(probe, tmp_path, monkeypatch, options):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    base = ['probe','--bundle',str(bundle),'--expected-sha256',hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording']
    if not any(item == '--manual-skip-after' for item in options):
        options = options + ['--manual-skip-after','4']
    monkeypatch.setattr(sys, 'argv', base + options)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


@pytest.mark.parametrize('flags', [[], ['--live-audio'], ['--skip'],
    ['--live-audio','--skip','--repeat'], ['--live-audio','--skip','--visual'],
    ['--live-audio','--skip','--observe-transport']])
def test_restore_skipped_requires_isolated_skip_scenario(probe, tmp_path, monkeypatch, flags):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(sys, 'argv', ['probe','--bundle',str(bundle),'--expected-sha256',
        hashlib.sha256(bundle.read_bytes()).hexdigest(),'--run-synthetic-recording','--restore-skipped',*flags])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_generated_audio_guards_reject_wrong_identity_before_process(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'synthetic bundle')
    source = tmp_path / 'outside.wav'
    source.write_bytes(b'not a wave file')
    monkeypatch.setattr(probe, 'ROOT', tmp_path)
    (tmp_path / 'data/spikes').mkdir(parents=True)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    base = ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording', '--generated-audio', str(source)]
    for suffix in ([], ['--expected-audio-sha256', '0' * 64],
                   ['--expected-audio-sha256', hashlib.sha256(source.read_bytes()).hexdigest()],
                   ['--expected-audio-sha256', '0' * 64, '--live-audio', '--repeat']):
        monkeypatch.setattr(sys, 'argv', base + suffix)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2
    malformed = tmp_path / 'data/spikes/malformed.wav'
    malformed.write_bytes(b'not a wave file')
    monkeypatch.setattr(sys, 'argv', base[:-1] + [str(malformed), '--expected-audio-sha256', hashlib.sha256(malformed.read_bytes()).hexdigest()])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_generated_audio_experiment_reuses_similarity_and_compiles(probe):
    # Ten seconds of non-constant synthetic PCM; this is not an OBS run.
    from array import array
    samples = array('h', (int(1000 * ((i // 400) % 8)) for i in range(80000)))
    experiment = probe.generated_audio_experiment(probe.OBS_EXPERIMENT, samples.tobytes())
    assert 'generated_audio_similarity' in experiment
    assert 'Generated audio did not match OBS recording' in experiment
    assert 'Unrelated reference falsely matched' in experiment
    compile(experiment, '<synthetic OBS experiment>', 'exec')
    full = probe.generated_audio_experiment(probe.OBS_EXPERIMENT, samples.tobytes(), full_track=True)
    assert 'minimum = 198' in full
    assert 'decoded_frames=len(pcm)//4' in full
    compile(full, '<full-track OBS experiment>', 'exec')
    # Exercise the exact injected comparator: a short surviving fragment must
    # not satisfy the near-full-duration claim, even when it is a perfect match.
    tree = ast.parse(full)
    run = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'run')
    functions = [node for node in ast.walk(run) if isinstance(node, ast.FunctionDef) and node.name in ('_envelope', 'similarity')]
    namespace = {'array': array, 'math': __import__('math'), 'sys': sys}
    exec(compile(ast.Module(body=functions, type_ignores=[]), '<audio comparison>', 'exec'), namespace)
    reference = namespace['_envelope'](samples.tobytes())
    assert namespace['similarity'](reference, samples.tobytes())['matched']
    assert not namespace['similarity'](reference, samples.tobytes()[:-4000])['matched']


def test_generated_reference_is_bounded_pcm_and_downsampled(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    spikes = tmp_path / 'data/spikes'; spikes.mkdir(parents=True)
    source = spikes / 'generated.wav'
    with wave.open(str(source), 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\xe8\x03\x18\xfc' * 480000)
    monkeypatch.setattr(probe, 'ROOT', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
        '--run-synthetic-recording', '--generated-audio', str(source), '--expected-audio-sha256', hashlib.sha256(source.read_bytes()).hexdigest()])
    assert probe.arguments().generated_audio == source.resolve()
    monkeypatch.setattr(sys, 'argv', sys.argv + ['--live-audio'])
    assert probe.arguments().live_audio is True
    monkeypatch.setattr(sys, 'argv', sys.argv + ['--full-track'])
    assert probe.arguments().full_track is True
    monkeypatch.setattr(sys, 'argv', sys.argv + ['--visual'])
    assert probe.arguments().visual is True and probe.arguments().full_track is True
    decoded = probe.decode_reference(source)
    assert len(decoded) == 80000 * 2 and set(decoded) == {0}
    raw = source.read_bytes(); source.write_bytes(raw[:-4])
    with pytest.raises(ValueError, match='Incomplete'):
        probe.decode_reference(source)


def test_generated_visual_check_requires_and_decodes_recorded_frames(probe):
    from array import array
    samples = array('h', ((i % 2000) * (1 + ((i // 400) % 8)) for i in range(80000)))
    base = probe.generated_audio_experiment(probe.OBS_EXPERIMENT, samples.tobytes(), full_track=True)
    with pytest.raises(RuntimeError, match='fixture mismatch'):
        probe.add_recorded_visual_check(base)
    marked = base.replace("'generated_audio_similarity':comparison,", "'visual_red_pixels':visual_red,'generated_audio_similarity':comparison,", 1)
    checked = probe.add_recorded_visual_check(marked)
    assert 'recorded_frame_at(3)' in checked and 'recorded_frame_at(8)' in checked
    assert 'Expected image absent from recorded video' in checked
    assert 'Expected overlay shape absent from recorded video' in checked
    assert "'recorded_red_3s':recorded_red_3s" in checked
    compile(checked, '<generated recorded visual experiment>', 'exec')


def test_visual_overlay_requires_matching_positions_and_real_overlay(probe):
    background = bytes((240, 32, 32, 255)) * (64 * 36)
    reference = bytearray(background); captured = bytearray(background); unrelated = bytearray(background)
    for i in range(60):
        reference[i * 4:i * 4 + 4] = b'\0\0\0\xff'
        captured[i * 4:i * 4 + 4] = b'\0\0\0\xff'
        unrelated[(i + 300) * 4:(i + 300) * 4 + 4] = b'\0\0\0\xff'
    assert probe.visual_overlay_overlap(reference, captured)['matched'] is True
    assert probe.visual_overlay_overlap(reference, unrelated)['matched'] is False
    assert probe.visual_overlay_overlap(background, captured)['matched'] is False
    with pytest.raises(ValueError, match='Invalid visual'):
        probe.visual_overlay_overlap(reference, b'bad')


def test_slideshow_requires_order_and_changing_video_frames(probe):
    def frame(rgb):
        return bytes((*rgb, 255)) * (64 * 36)
    red, green, yellow, blue = map(frame, ((240, 32, 32), (32, 220, 32), (220, 220, 32), (32, 32, 240)))
    assert probe.slideshow_sequence([blue, red, green, yellow, blue])['matched'] is True
    assert probe.slideshow_sequence([red, green, yellow, red, blue])['matched'] is False
    assert probe.slideshow_sequence([red, green, blue, red])['matched'] is False
    assert probe.slideshow_sequence([red, blue, yellow, green])['matched'] is False
    assert probe.slideshow_sequence([red, blue, red, green, yellow, blue])['matched'] is False
    with pytest.raises(ValueError, match='Invalid slideshow'):
        probe.classify_slideshow_frame(b'bad')


def test_slideshow_recording_check_composes_into_obs_experiment(probe):
    base = probe.OBS_EXPERIMENT.replace("'matching_stereo_windows':good,", "'visual_red_pixels':visual_red,'matching_stereo_windows':good,", 1)
    experiment = probe.add_slideshow_recording_check(base)
    compile(experiment, '<slideshow OBS experiment>', 'exec')
    assert 'Expected slideshow and animated video missing from recording' in experiment
    with pytest.raises(RuntimeError, match='fixture mismatch'):
        probe.add_slideshow_recording_check(probe.OBS_EXPERIMENT)


def test_visual_recovery_requires_recorded_before_and_after_frames(probe):
    base = probe.OBS_EXPERIMENT.replace("'matching_stereo_windows':good,", "'visual_red_pixels':visual_red,'matching_stereo_windows':good,", 1)
    experiment = probe.add_visual_recovery_recording_check(base)
    compile(experiment, '<visual recovery OBS experiment>', 'exec')
    assert 'red_at(3)' in experiment and 'red_at(32)' in experiment
    assert 'Expected recovery was absent from recording' in experiment
    with pytest.raises(RuntimeError, match='fixture mismatch'):
        probe.add_visual_recovery_recording_check(probe.OBS_EXPERIMENT)


def test_vst_recorded_windows_require_stereo_effect_and_dry_return(probe):
    dry = [1000, 20, 20, 1200]; wet = [700, 20, 20, 850]
    windows = [dry[:] for _ in range(42)]
    for i in range(20, 26): windows[i] = wet[:]
    assert probe.vst_window_effect(windows)['matched'] is True
    control = probe.vst_window_effect([dry[:] for _ in range(42)])
    assert control['matched'] is False and control['stable_without_effect'] is True
    assert probe.vst_window_effect(windows)['stable_without_effect'] is False
    broken = [row[:] for row in windows]
    for i in range(34, 40): broken[i][3] = 300
    assert probe.vst_window_effect(broken)['matched'] is False
    transient = [row[:] for row in windows]; transient[37][0] = 100
    assert probe.vst_window_effect(transient)['matched'] is True
    assert probe.vst_window_effect(transient)['low_level_windows'][2] == [37]
    for i in (34, 35): transient[i][0] = 100
    assert probe.vst_window_effect(transient)['matched'] is False
    assert probe.vst_window_effect(windows[:39])['matched'] is False
    experiment = probe.add_vst_recording_check(probe.OBS_EXPERIMENT)
    compile(experiment, '<packaged VST OBS experiment>', 'exec')
    assert 'VST dry/wet/dry recording did not match' in experiment
    control_experiment = probe.add_vst_recording_check(probe.OBS_EXPERIMENT, negative_control=True)
    compile(control_experiment, '<packaged VST OBS control>', 'exec')
    assert 'Disabled VST control was not stable' in control_experiment


def test_tone_diagnostic_distinguishes_silence_and_phase_inversion(probe):
    from array import array
    import math
    samples = array('h')
    for i in range(48000 * 12):
        left = int(18000 * math.sin(2 * math.pi * 440 * i / 48000))
        right = int(18000 * math.sin(2 * math.pi * 660 * i / 48000))
        if 6 * 48000 <= i < int(6.5 * 48000): left = -left
        if 7 * 48000 <= i < int(7.05 * 48000): right = 0
        samples.extend((left, right))
    result = probe.tone_continuity(samples)
    assert result['channels']['left']['low_rms_windows'] == []
    assert {jump['seconds'] for jump in result['channels']['left']['phase_changes']} >= {6.0, 6.5}
    assert {row['seconds'] for row in result['channels']['right']['low_rms_windows']} == {7.0}
    with pytest.raises(ValueError, match='too short'):
        probe.tone_continuity(samples[:100])
    experiment = probe.add_tone_diagnostic(probe.add_vst_recording_check(probe.OBS_EXPERIMENT, negative_control=True))
    compile(experiment, '<synthetic tone diagnostic>', 'exec')
    assert 'direct_tone=tone_continuity' in experiment and 'obs_tone=tone_continuity' in experiment
    long_experiment = probe.add_tone_diagnostic(probe.add_vst_recording_check(probe.OBS_EXPERIMENT, negative_control=True), long_tone=True)
    compile(long_experiment, '<long synthetic tone diagnostic>', 'exec')
    assert 'direct_elapsed>=29' in long_experiment
    observed = probe.add_transport_diagnostic(probe.add_vst_recording_check(probe.OBS_EXPERIMENT, negative_control=True))
    compile(observed, '<observed transport diagnostic>', 'exec')
    assert 'record_confirmed_ns=time.monotonic_ns()' in observed and 'obs_tone=tone_continuity(values)' in observed


def test_vst_product_requires_dedicated_synthetic_live_scenario(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    base = ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording', '--vst2-product']
    for flags in ([], ['--live-audio'], ['--live-audio', '--repeat', '--visual']):
        monkeypatch.setattr(sys, 'argv', base + flags)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2
    monkeypatch.setattr(sys, 'argv', base[:-1] + ['--vst2-control'])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
    monkeypatch.setattr(sys, 'argv', base + ['--live-audio', '--repeat', '--vst2-diagnostic'])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
    monkeypatch.setattr(sys, 'argv', base + ['--live-audio', '--repeat', '--vst2-control', '--tone-long'])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
    monkeypatch.setattr(sys, 'argv', base + ['--live-audio', '--repeat', '--observe-transport'])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_slideshow_requires_explicit_safe_scenario(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    base = ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording', '--slideshow']
    for flags in ([], ['--visual'], ['--visual', '--live-audio']):
        monkeypatch.setattr(sys, 'argv', base + flags)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2


def test_visual_recovery_requires_a_dedicated_synthetic_scenario(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    base = ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording', '--visual-recovery']
    for flags in ([], ['--visual'], ['--visual', '--live-audio'], ['--visual', '--live-audio', '--repeat', '--slideshow']):
        monkeypatch.setattr(sys, 'argv', base + flags)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2


def test_generated_visual_requires_full_live_track_before_any_process(probe, tmp_path, monkeypatch):
    bundle = tmp_path / 'bundle.flatpak'; bundle.write_bytes(b'bundle')
    spikes = tmp_path / 'data/spikes'; spikes.mkdir(parents=True)
    source = spikes / 'generated.wav'
    with wave.open(str(source), 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\0\0\0\0' * 480000)
    monkeypatch.setattr(probe, 'ROOT', tmp_path)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    base = ['probe', '--bundle', str(bundle), '--expected-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest(),
            '--run-synthetic-recording', '--generated-audio', str(source), '--expected-audio-sha256',
            hashlib.sha256(source.read_bytes()).hexdigest(), '--visual']
    for flags in ([], ['--live-audio'], ['--live-audio', '--full-track', '--repeat']):
        monkeypatch.setattr(sys, 'argv', base + flags)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2


@pytest.mark.parametrize('flags', [
    ['--manual-skip'],
    ['--manual-skip', '--live-audio', '--repeat'],
    ['--manual-skip', '--live-audio', '--skip'],
    ['--manual-skip', '--live-audio', '--edit'],
    ['--manual-skip', '--live-audio', '--visual'],
])
def test_manual_skip_requires_an_isolated_live_audio_scenario(probe, tmp_path, monkeypatch, flags):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'test')
    monkeypatch.setattr(sys, 'argv', ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64,
                                    '--run-synthetic-recording', *flags])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.arguments()
    assert error.value.code == 2
