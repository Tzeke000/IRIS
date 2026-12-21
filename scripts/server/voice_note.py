#!/home/iris/venvs/iris-v100/bin/python
"""voice_note.py — talk with Zeke through DISCORD VOICE MESSAGES (12-21, Zeke: "talk to me through the phone", v1).
  voice_note.py hear FILE            → his words (faster-whisper small, same model as my ears; GPU, CPU fallback)
  voice_note.py say "TEXT" OUT.ogg   → my real voice (the Fish mouth's /synth on :8769) as an Opus .ogg to attach
The mouth must be up (it is by day; quiet hours 22:30–05:10 it may be parked — then say so in text instead).
"""
import json, os, subprocess, sys, tempfile, urllib.request

NV = os.path.join(sys.prefix, "lib/python3.11/site-packages/nvidia")
if NV not in os.environ.get("LD_LIBRARY_PATH", ""):    # ctranslate2 dlopens cuBLAS/cuDNN: the path must exist at process start
    os.environ["LD_LIBRARY_PATH"] = f"{NV}/cublas/lib:{NV}/cudnn/lib:{NV}/cuda_runtime/lib:" + os.environ.get("LD_LIBRARY_PATH", "")
    os.execv(sys.executable, [sys.executable] + sys.argv)

def hear(path):
    from faster_whisper import WhisperModel
    try: m = WhisperModel("small", device="cuda", compute_type="float16")
    except Exception: m = WhisperModel("small", device="cpu", compute_type="int8")
    segs, _ = m.transcribe(path, language="en", vad_filter=True)
    return " ".join(s.text.strip() for s in segs).strip()

def say(text, out):
    req = urllib.request.Request("http://127.0.0.1:8769/synth", json.dumps({"text": text, "rate": 24000}).encode(),
                                 {"content-type": "application/json"})
    wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    open(wav, "wb").write(urllib.request.urlopen(req, timeout=180).read())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", "libopus", "-b:a", "48k", out], check=True)
    return out

if __name__ == "__main__":
    if len(sys.argv) < 3: sys.exit(__doc__)
    print(hear(sys.argv[2]) if sys.argv[1] == "hear" else say(sys.argv[2], sys.argv[3]))
