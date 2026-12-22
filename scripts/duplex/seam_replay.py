"""scripts/duplex/seam_replay.py - how many of his words reach me across session hand-offs (duplex-1222).

Joins wav files (16 kHz mono; his channel; saved clips end in 0.6-1.1 s of silence, so each join is "he
paused, then went on") and plays them as one live mic through the real mic_source protocol and runs the real
cmd_listen / cmd_bargein_watch back to back in voice_reader's order, real Silero VAD, with the hand-off gaps
measured in the live journal. Then compares the words of everything the sessions captured with the words of
the whole recording (faster-whisper small, CPU). Prints numbers only, never his words.

Not modelled: smart-turn / grace rounds, the streaming sidecar, my mouth's bleed (headset), the host's own delay.

usage: iris-v100 python scripts/duplex/seam_replay.py --ring off|on [--handoff 1.0] FILE.wav [FILE.wav ..]
"""
import argparse
import difflib
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "voice"), str(ROOT / "tests")]
import test_bargein_tiered_daemon as tb  # noqa: E402
import test_mic_ring as tm  # noqa: E402
import wren_voice_core as core  # noqa: E402
import wren_voice_status  # noqa: E402

BARGE_HANDOFF_S = 0.31     # barge end -> daemon returns, live p50


def load(path):
    with wave.open(path) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, path
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def run(audio, ring, handoff, vad):
    got, ctl = [], {"ear_ring": ring, "tier_min_rms_dbfs": -50.0, "tier_duck_db": 0.0}
    wren_voice_status.read_control = lambda: dict(ctl)
    core.wl._transcribe_array = lambda a: (got.append(np.asarray(a)), "these are his words")[1]
    tower = tm.Tower(np.concatenate([np.zeros(16000, np.float32), audio, np.zeros(16000, np.float32)]))
    core._net_audio.MIC_SOURCE = tower.addr
    ctx = tb.Ctx()
    ctx.speaking, ctx.vad_model = False, vad
    end = tower.t0 + tower.audio.size / 16000
    while time.time() < end:
        if "no speech" in str(core.cmd_listen(ctx, {"timeout_seconds": 3})):
            continue
        time.sleep(handoff)
        while time.time() < end:                       # my reply plays: a barge re-opens the watch
            if "no_barge" in str(core.cmd_bargein_watch(ctx, {"tiers": True, "cap_s": 4})):
                break
            time.sleep(BARGE_HANDOFF_S)
    tower.srv.close()
    return got


def coverage(audio, got, vad):
    """Share of his voiced 32 ms frames that some session captured (each capture is an exact slice of audio)."""
    seen = np.zeros(audio.size + 32000, bool)
    n = 1 << int(np.ceil(np.log2(2 * audio.size)))
    spec = np.fft.rfft(audio, n)
    for x in got:
        lag = int(np.argmax(np.fft.irfft(spec * np.conj(np.fft.rfft(x, n)), n)[:audio.size]))
        seen[lag:lag + x.size] = True
    import torch
    vad.reset_states()
    voiced = [i for i in range(0, audio.size - 511, 512)
              if float(vad(torch.from_numpy(audio[i:i + 512].copy()), 16000)) >= 0.5]
    return 100 * sum(seen[i:i + 512].mean() > 0.5 for i in voiced) / max(1, len(voiced))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--handoff", type=float, default=tm.HANDOFF_S)
    ap.add_argument("--ring", choices=("off", "on"), required=True)
    ap.add_argument("wavs", nargs="+")
    a = ap.parse_args()
    from faster_whisper import WhisperModel
    from silero_vad import load_silero_vad
    vad, asr = load_silero_vad(onnx=False), WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)

    def words(x):
        segs, _ = asr.transcribe(x, language="en", beam_size=1, condition_on_previous_text=False)
        return re.findall(r"[a-z0-9']+", " ".join(s.text for s in segs).lower())

    class _Resp:
        def read(self):
            return b"{}"
    core._req.urlopen = lambda u, timeout=0: _Resp()
    core.is_muted = lambda: False
    core._duplex_episode_log = core.set_state = core._save_utt_wav = core.wl.append_transcript = lambda *a, **k: None
    core._smart_extend_cfg = core._speaker_end_silence = lambda: None
    core._endpoint_incomplete = core._looks_incomplete = lambda a: False
    core._eot_on = lambda: False
    core._self_voice_score = lambda a, bar: None
    core._voice_id_verdict = lambda a, *_: {"status": "matched", "speaker": "zeke"}
    core._voice_id_line = lambda a, v=None: ""
    core.wren_pace.analyze = lambda *a: ({}, "")
    audio = np.concatenate([load(p) for p in a.wavs])
    ref = words(audio)
    got = run(audio, a.ring == "on", a.handoff, vad)
    hyp = [w for x in got for w in words(x)]
    ok = sum(m.size for m in difflib.SequenceMatcher(None, ref, hyp, autojunk=False).get_matching_blocks())
    print(f"{audio.size / 16000:.0f} s, hand-off {a.handoff} s, ear_ring {a.ring}: captured "
          f"{coverage(audio, got, vad):.1f} % of his voiced audio, {ok}/{len(ref)} words, {len(got)} sessions")


if __name__ == "__main__":
    main()
