"""Isolated, offline ACE-Step 1.5 DiT-only experiment; output is local."""
import json
import resource
import time
from pathlib import Path

import torch

from acestep import model_downloader
from acestep.handler import AceStepHandler
from acestep.inference import GenerationConfig, GenerationParams, generate_music

# Upstream's model-presence check insists on the 1.7B LM even for DiT-only
# inference. Exclude that unused component; all actually loaded weights remain
# the pinned official snapshot. The sandbox has no network.
model_downloader.MAIN_MODEL_COMPONENTS = [name for name in model_downloader.MAIN_MODEL_COMPONENTS
                                          if name != "acestep-5Hz-lm-1.7B"]
out = Path("/output")
out.mkdir(exist_ok=True)
record = {"model": "ACE-Step/Ace-Step1.5@19671f406d603126926c1b7e2adc169acbcade22",
          "mode": "DiT-only", "quantization_requested": "int8_weight_only",
          "steps": 8, "seed": 42, "runs": []}


def save():
    temp = out / "metrics.json.tmp"
    temp.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(out / "metrics.json")


start = time.perf_counter()
handler = AceStepHandler()
status, ready = handler.initialize_service(project_root="/work", config_path="acestep-v15-turbo",
                                            device="cuda", use_flash_attention=False, compile_model=False,
                                            offload_to_cpu=True, offload_dit_to_cpu=True,
                                            quantization="int8_weight_only")
record["initialization_seconds"] = round(time.perf_counter() - start, 3)
record["initialization_status"] = status
record["actual_quantization"] = getattr(handler, "quantization", None)
save()
print("INITIALIZATION", ready, status, flush=True)
if not ready:
    raise SystemExit(1)

lyrics = """[Verse]
Ráno se město probouzí
nový den oknem prochází
ulice tiše čekají
na příběhy, co začínají

[Chorus]
Zprávy nám zpívají
co se dnes kolem nás děje
melodie nás spojují
a každý nový den hřeje
"""

for index, duration in enumerate((10.0, 45.0, 45.0, 45.0)):
    torch.cuda.reset_peak_memory_stats()
    params = GenerationParams(caption="Czech language, melodic pop, clear vocal, piano and acoustic guitar, 100 bpm",
                              lyrics=lyrics, vocal_language="cs", bpm=100, duration=duration, inference_steps=8,
                              seed=42, thinking=False, use_cot_metas=False, use_cot_caption=False,
                              use_cot_language=False)
    config = GenerationConfig(batch_size=1, use_random_seed=False, audio_format="wav")
    run_dir = out / ("warmup" if index == 0 else f"run-{index}")
    run_dir.mkdir(exist_ok=True)
    begin = time.perf_counter()
    # This marker describes only the test process. A monitor must also check
    # process liveness and the completed run interval before claiming overlap.
    state = out / 'state.json'
    pending = out / 'state.json.tmp'
    pending.write_text(json.dumps({'run': index, 'phase': 'generating', 'start_monotonic': begin}), encoding='utf-8')
    pending.replace(state)
    result = generate_music(handler, None, params, config, save_dir=str(run_dir))
    end = time.perf_counter()
    elapsed = end - begin
    entry = {"run": index, "duration_requested": duration, "seconds": round(elapsed, 3),
             "start_monotonic": begin, "end_monotonic": end,
             "success": result.success, "error": result.error,
             "files": [audio.get("path") for audio in result.audios],
             "peak_torch_allocated_mib": round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1),
             "peak_torch_reserved_mib": round(torch.cuda.max_memory_reserved() / (1024 * 1024), 1),
             "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}
    record["runs"].append(entry)
    save()
    pending.write_text(json.dumps({'run': index, 'phase': 'completed', 'end_monotonic': end}), encoding='utf-8')
    pending.replace(state)
    print("RESULT", json.dumps(entry, ensure_ascii=False), flush=True)
    if not result.success or not result.audios or any(not audio.get("path") or not Path(audio["path"]).is_file() for audio in result.audios):
        raise SystemExit(2)
