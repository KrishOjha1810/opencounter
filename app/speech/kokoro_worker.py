# SPDX-License-Identifier: GPL-3.0-or-later
"""Long-lived Kokoro worker, run as a SEPARATE PROCESS like the Piper one:
Kokoro (Apache-2.0) turns Hindi into sounds through espeak-ng, which is
GPL-3.0-or-later, so it stays out of the main process.

argv: model.onnx voices.bin VOICE SPEED
VOICE is one Kokoro voice ("hf_beta") or a blend ("hf_alpha:0.5,hf_beta:0.5"):
the blend is OpenCounter's own voice, not any one speaker's.
Reads {"text", "out"} per line on stdin, answers {"ok", "out"} per line."""
import json
import sys
import wave

import numpy as np
from kokoro_onnx import Kokoro


def style(k: Kokoro, spec: str):
    if ":" not in spec and "," not in spec:
        return spec
    parts = [p.split(":") for p in spec.split(",") if p.strip()]
    total = sum(float(w) for _, w in parts)
    return sum(k.voices[v.strip()] * (float(w) / total) for v, w in parts)


def main():
    model, voices, spec, speed = sys.argv[1:5]
    k = Kokoro(model, voices)
    voice = style(k, spec)
    k.create("नमस्ते", voice=voice, speed=float(speed), lang="hi")   # warm up
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            req = json.loads(line)
            a, sr = k.create(req["text"], voice=voice, speed=float(speed),
                             lang="hi")
            with wave.open(req["out"], "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes((np.clip(a, -1, 1) * 32767)
                              .astype("<i2").tobytes())
            print(json.dumps({"ok": True, "out": req["out"]}), flush=True)
        except Exception as e:  # keep serving
            print(json.dumps({"ok": False, "error": str(e)}), flush=True)


if __name__ == "__main__":
    main()
