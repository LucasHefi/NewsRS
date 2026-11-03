"""Synthetic ACE-Step failure probe; intended only for the offline sandbox."""
import json
import sys
import time
from pathlib import Path

import torch
from acestep import model_downloader
from acestep.handler import AceStepHandler
from acestep.inference import GenerationConfig, GenerationParams, generate_music

mode = sys.argv[1] if len(sys.argv) == 2 else ''
if mode not in ('oom', 'cancel') or not torch.cuda.is_available():
    raise SystemExit(2)

out = Path('/output')

def record(**values):
    temp = out / 'failure-state.tmp'
    temp.write_text(json.dumps(values, ensure_ascii=False), encoding='utf-8')
    temp.replace(out / 'failure-state.json')

# This is a per-process allocator limit; it does not reserve GPU memory or
# change limits for other programs. It intentionally differs from production.
if mode == 'oom':
    torch.cuda.set_per_process_memory_fraction(.10, 0)
model_downloader.MAIN_MODEL_COMPONENTS = [item for item in model_downloader.MAIN_MODEL_COMPONENTS
                                          if item != 'acestep-5Hz-lm-1.7B']
record(mode=mode, phase='initializing', monotonic=time.monotonic(), fraction=.10 if mode == 'oom' else None)
handler = AceStepHandler()
try:
    status, ready = handler.initialize_service(project_root='/work', config_path='acestep-v15-turbo',
        device='cuda', use_flash_attention=False, compile_model=False, offload_to_cpu=True,
        offload_dit_to_cpu=True, quantization='int8_weight_only')
    if not ready:
        error = str(status)
        record(mode=mode, phase='failed', stage='initialization', oom='out of memory' in error.lower(),
               monotonic=time.monotonic(), actual_quantization=str(getattr(handler, 'quantization', None)))
        raise SystemExit(2)
    params = GenerationParams(caption='Czech language, melodic pop, clear vocal, piano and acoustic guitar, 100 bpm',
        lyrics='[Verse]\nRáno se město probouzí\nnový den oknem prochází\n[Chorus]\nZprávy nám zpívají\n',
        vocal_language='cs', bpm=100, duration=45.0, inference_steps=8, seed=42, thinking=False,
        use_cot_metas=False, use_cot_caption=False, use_cot_language=False)
    config = GenerationConfig(batch_size=1, use_random_seed=False, audio_format='wav')
    record(mode=mode, phase='generating', monotonic=time.monotonic(),
           actual_quantization=str(getattr(handler, 'quantization', None)))
    result = generate_music(handler, None, params, config, save_dir=str(out / 'generated'))
    record(mode=mode, phase='completed' if result.success else 'failed', stage='generation',
           oom='out of memory' in str(result.error).lower(), monotonic=time.monotonic(),
           audio_count=len(result.audios or []))
    raise SystemExit(0 if result.success else 2)
except torch.cuda.OutOfMemoryError:
    record(mode=mode, phase='failed', stage='exception', oom=True, monotonic=time.monotonic())
    raise SystemExit(2)
