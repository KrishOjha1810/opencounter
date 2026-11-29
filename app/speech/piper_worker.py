# SPDX-License-Identifier: GPL-3.0-or-later
"""Long-lived Piper worker, run as a SEPARATE PROCESS so the rest of
OpenCounter stays separately licensed (the Piper engine is GPL-3.0-or-later).
Reads one JSON object per line on stdin: {"text": ..., "out": path};
writes one JSON line per request on stdout: {"ok": true, "out": path}."""
import json
import sys
import wave

from piper import PiperVoice


def main():
    voice = PiperVoice.load(sys.argv[1])
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            req = json.loads(line)
            with wave.open(req["out"], "wb") as w:
                voice.synthesize_wav(req["text"], w)
            print(json.dumps({"ok": True, "out": req["out"]}), flush=True)
        except Exception as e:  # keep serving
            print(json.dumps({"ok": False, "error": str(e)}), flush=True)


if __name__ == "__main__":
    main()
