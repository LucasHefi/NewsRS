"""Entry point for one offline ACE-Step generation inside its sandbox.

This file is executed only in the separately provisioned ACE-Step Python
environment. User input is read from a private file, never command arguments.
"""
import json
import os
from pathlib import Path
import threading

from acestep import model_downloader
from acestep.handler import AceStepHandler
from acestep.inference import GenerationConfig, GenerationParams, generate_music

model_downloader.MAIN_MODEL_COMPONENTS = [name for name in model_downloader.MAIN_MODEL_COMPONENTS
                                          if name != 'acestep-5Hz-lm-1.7B']
work = Path('/output')
request = json.loads((work / 'request.json').read_text(encoding='utf-8'))
handler = AceStepHandler()
status, ready = handler.initialize_service(project_root='/work', config_path='acestep-v15-turbo',
    device='cuda', use_flash_attention=False, compile_model=False, offload_to_cpu=True,
    offload_dit_to_cpu=True, quantization='int8_weight_only')
if not ready:
    raise RuntimeError('ACE-Step initialization failed')
params = GenerationParams(caption=request['style'], lyrics=request['lyrics'], vocal_language='cs',
    duration=float(request['duration_seconds']), inference_steps=request['steps'], seed=request['seed'],
    thinking=False, use_cot_metas=False, use_cot_caption=False, use_cot_language=False)
config = GenerationConfig(batch_size=1, use_random_seed=False, audio_format='wav')
_phase_lock = threading.Lock()
_last_phase = 0


def report_phase(_estimate, desc=None):
    """Expose only fixed engine phase transitions, never its time-based estimate."""
    global _last_phase
    if not isinstance(desc, str):
        return
    phase = {'Preparing inputs...': 51, 'Decoding audio...': 80,
             'Preparing audio data...': 99}.get(desc)
    if desc.startswith('Generating music (batch size: ') and desc.endswith(')...'):
        phase = 52
    if phase is None:
        return
    with _phase_lock:
        if phase > _last_phase:
            print(f'\n[NEWSRS ACE] {phase}', flush=True)
            _last_phase = phase


result = generate_music(handler, None, params, config, save_dir=str(work / 'generated'), progress=report_phase)
if not result.success or len(result.audios) != 1:
    raise RuntimeError('ACE-Step generation failed')
audio = Path(result.audios[0]['path'])
if not audio.is_absolute() or not audio.resolve(strict=True).is_relative_to((work / 'generated').resolve(strict=True)):
    raise RuntimeError('Unexpected output path')
if audio.is_symlink() or not audio.is_file():
    raise RuntimeError('Unexpected output file')
os.link(audio, work / 'song.wav', follow_symlinks=False)
