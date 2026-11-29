# Third-party components

| Component | Use | Licence | Note |
|---|---|---|---|
| Oriserve Whisper-Hindi2Hinglish-Swift (CTranslate2 int8 conversion `MSpider3/whisper-hindi2hinglish-swift-ct2`, rev 484362f) | speech to text | Apache-2.0 | downloaded at build time, not in git |
| faster-whisper, CTranslate2 | running the speech model | MIT | |
| Piper (`piper-tts`, OHF-Voice/piper1-gpl) | text to speech | GPL-3.0-or-later | run as a separate process (`app/speech/piper_worker.py`) |
| Piper voice `hi_IN-priyamvada-medium` (`rhasspy/piper-voices`, rev 7d19129) | Hindi voice | trained on CC BY-NC-SA 4.0 data | **non-commercial only**; must be replaced before any paid use |
| RapidOCR (`rapidocr_onnxruntime`, PP-OCRv4 models) | reading supplier bills | Apache-2.0 | |
| ONNX Runtime | running the OCR models | MIT | |
| FastAPI, Uvicorn, Starlette, httpx, RapidFuzz, Pillow, NumPy, PyAV | server, matching, images, audio | MIT / BSD / HPND / LGPL (PyAV wheels bundle FFmpeg, LGPL) | |

Not affiliated with Meta (WhatsApp) or Tally Solutions. The Tally service in this repo is a mock that imitates TallyPrime's XML interface for demos; a real TallyPrime can be attached with `OC_TALLY_URL`.
