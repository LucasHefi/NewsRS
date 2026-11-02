#!/usr/bin/env python3
"""Encode synthetic H.264/AAC in the installed OBS Flatpak, without streaming."""
import subprocess
import sys


PROBE = '''import math, pathlib, struct, subprocess, tempfile, wave
with tempfile.TemporaryDirectory(prefix="newsrs-encode-") as temporary:
    p = pathlib.Path(temporary)
    frame = bytes([90]) * (320 * 180) + bytes([128]) * (320 * 180 // 2)
    (p / "test.yuv").write_bytes(frame * 30)
    with wave.open(str(p / "test.wav"), "wb") as w:
        w.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 1000 * i / 48000))) for i in range(48000)))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pixel_format", "yuv420p",
                    "-video_size", "320x180", "-framerate", "30", "-i", str(p / "test.yuv"), "-i", str(p / "test.wav"),
                    "-c:v", "h264_nvenc", "-c:a", "aac", "-shortest", str(p / "test.mp4")], check=True)
    subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,width,height",
                    "-of", "compact", str(p / "test.mp4")], check=True)
'''


if __name__ == "__main__":
    command = ["flatpak", "run", "--nofilesystem=host", "--nodevice=all", "--device=dri",
               "--command=python3", "com.obsproject.Studio", "-c", PROBE]
    sys.exit(subprocess.run(command, timeout=60).returncode)
