"""The single local YuE2 build exercised on the target Linux machine.

No binary is downloaded or executed by detection. Other builds need an
explicit future installation and verification workflow.
"""
from pathlib import Path
import sys

from newsrs.yue_worker import YueRuntime

LOCAL_HASHES = {
    "yue-synth": "595c96ce2806f11dfd91ac4dd86e0078bf8806b4e5d0f5553acca9eea5f3c5f6",
    "libggml.so.0": "28a963b15272a4f59c5e2560aab1db547977eb9d6fac3a69af4840a9c8b05d51",
    "libggml-base.so.0": "cfb7f23295d6357771e42c40f391d575c59d5cdca68cb2c94c70d319b36e5bb5",
    "libggml-cpu.so.0": "588cf652b416b273a0f31c2d353af96fc947d041731892ff1f931bc815d57351",
    "libggml-vulkan.so.0": "71a51b5ebfd61071759525d36bf01b5ef4c38fe95d6380d9cba3b3cd0d5f1dd6",
    "model": "41121ce97786d7795a325bcf123ca196956c03bb252c9e75384cfc1f2fc19e6b",
    "vae": "93e49dfb1970e89ad64cacb17cf13b5d05f6bb30ef7ed3adae3050bcb728638a",
}


def local_recording_studio_runtime() -> YueRuntime | None:
    if not sys.platform.startswith("linux"):
        return None
    root = Path.home() / ".local/share/localhost-recording-studio"
    engine_dir = root / "engines/yue2.cpp/build"
    model_dir = root / "models/yue2-3b/gguf"
    runtime = YueRuntime(engine_dir, model_dir / "YuE2-3B-Q8_0.gguf", model_dir / "YuE2-Vae-F32.gguf", LOCAL_HASHES.copy())
    if not (engine_dir / "yue-synth").is_file() or not runtime.model.is_file() or not runtime.vae.is_file():
        return None
    return runtime
