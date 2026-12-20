#!/usr/bin/env python3
"""mix_notes.py — plain-language mix notes for a bounce (Zeke's ear outranks every line of this).

    ~/venvs/musicai/bin/python -I scripts/music/mix_notes.py BOUNCE.wav [--map OUT/song_map.json] [--json notes.json]

Without --map it runs analyze_song.py first (stems + beats + structure + key only, ~1-3 min CPU) into BOUNCE_analysis/.
Measures: integrated LUFS + true peak (pyloudnorm, BS.1770; 4x oversampled peak), clipped samples, L/R correlation,
per-section LUFS + vocal-vs-mix level (from the map's per-bar stem dB), per-section key (essentia, 4 profiles),
tempo drift (beat_this beats). Prints numbered notes; every number is printed so a note can be checked.
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
STREAM_LUFS = -14.0   # Spotify/YouTube/Apple normalise toward -14..-16; louder just gets turned down


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def true_peak_db(x, sr):
    from scipy.signal import resample_poly
    return 20 * np.log10(max(np.max(np.abs(resample_poly(x, 4, 1, axis=0))), 1e-9))


def section_key(y, sr):
    import essentia.standard as es
    from scipy.signal import resample_poly
    mono = resample_poly(y.mean(axis=1), 44100, sr).astype(np.float32) if sr != 44100 else y.mean(axis=1).astype(np.float32)
    votes = {}
    for prof in ("edma", "krumhansl", "temperley", "bgate"):
        k, s, _ = es.KeyExtractor(profileType=prof)(mono)
        votes[f"{k} {s}"] = votes.get(f"{k} {s}", 0) + 1
    key, n = max(votes.items(), key=lambda kv: kv[1])
    return key, n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav")
    ap.add_argument("--map", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    import pyloudnorm as pyln
    import soundfile as sf

    wav = os.path.abspath(a.wav)
    mp = a.map
    if not mp:
        out = os.path.splitext(wav)[0] + "_analysis"
        mp = os.path.join(out, "song_map.json")
        if not os.path.isfile(mp):
            subprocess.run([sys.executable, "-I", os.path.join(HERE, "analyze_song.py"), wav, out,
                            "--skip", "chords,melody,midi,drums,curves,plot"], check=True)
    song = json.load(open(mp))
    y, sr = sf.read(wav, always_2d=True)
    meter = pyln.Meter(sr)
    m = {"lufs": meter.integrated_loudness(y), "true_peak_dbtp": true_peak_db(y, sr),
         "clipped_samples": int((np.abs(y) >= 0.999).sum()),
         "lr_correlation": float(np.corrcoef(y[:, 0], y[:, 1])[0, 1]) if y.shape[1] == 2 else 1.0}
    notes = []
    d = m["lufs"] - STREAM_LUFS
    notes.append(f"Loudness {m['lufs']:.1f} LUFS integrated — "
                 + (f"{d:.1f} dB over the -14 streaming target; platforms will turn it down, so extra limiting buys nothing."
                    if d > 1 else f"{-d:.1f} dB under -14; streaming will turn it UP only if the peak allows."
                    if d < -2 else "right at the -14 streaming target."))
    tp = m["true_peak_dbtp"]
    notes.append(f"True peak {tp:+.1f} dBTP" + (" — over -1 dBTP: lossy encoding (MP3/AAC/Opus) can clip; pull the limiter "
                                                "ceiling to -1." if tp > -1 else " — fine (<= -1 dBTP)."))
    if m["clipped_samples"]:
        notes.append(f"{m['clipped_samples']} samples sit at full scale (|x| >= 0.999) — real clipping in the bounce.")
    if m["lr_correlation"] < 0.2:
        notes.append(f"L/R correlation {m['lr_correlation']:.2f} — very wide or out of phase; check it in mono.")

    # per-section loudness + vocal level vs the mix (bar dB from analyze_song)
    bars = song["bars"]
    rows = []
    for s in song["sections"]:
        a0, a1 = int(s["start"] * sr), int(s["end"] * sr)
        seg = y[a0:a1]
        lufs = meter.integrated_loudness(seg) if len(seg) > sr * 0.5 else float("nan")
        bi = range(s["bar_index"][0], s["bar_index"][1] + 1)
        voc = float(np.median([bars[i]["vocals"] - bars[i]["full"] for i in bi]))
        key, votes = section_key(seg, sr) if len(seg) > sr * 4 else ("?", 0)
        rows.append({**{k: s[k] for k in ("label", "start", "end", "bars")}, "lufs": round(lufs, 1),
                     "vocal_rel_db": round(voc, 1), "key": key, "key_votes": votes})
    drops = [r for r in rows if r["label"] == "drop"]
    loudest = max(rows, key=lambda r: r["lufs"])
    for r in drops:
        if loudest["lufs"] - r["lufs"] > 1.5:
            notes.append(f"The drop at {mmss(r['start'])} is {loudest['lufs'] - r['lufs']:.1f} dB quieter than the "
                         f"{loudest['label']} at {mmss(loudest['start'])} ({r['lufs']} vs {loudest['lufs']} LUFS).")
    for p, r in zip(rows, rows[1:]):
        if r["label"] == "drop" and r["lufs"] - p["lufs"] < 2:
            notes.append(f"The drop at {mmss(r['start'])} lands only {r['lufs'] - p['lufs']:+.1f} dB over the "
                         f"{p['label']} before it — little contrast; pull the build down or push the drop.")
    for lab in sorted({r["label"] for r in rows}):   # same-label sections only: a drop vs a breakdown is arrangement
        vr = [r for r in rows if r["label"] == lab and r["vocal_rel_db"] > -30]   # sections that actually have vocals
        if len(vr) > 1:
            lo, hi = min(vr, key=lambda r: r["vocal_rel_db"]), max(vr, key=lambda r: r["vocal_rel_db"])
            if hi["vocal_rel_db"] - lo["vocal_rel_db"] > 6:
                notes.append(f"Vocal sits {hi['vocal_rel_db'] - lo['vocal_rel_db']:.0f} dB further back (vs the mix) in "
                             f"the {lab} at {mmss(lo['start'])} than in the {lab} at {mmss(hi['start'])} — intended?")

    # key: whole-song estimate vs each section's profile vote
    gk = song.get("key", {}).get("estimate")
    for r in rows:
        if gk and r["key_votes"] >= 3 and r["key"].lower() != gk.lower():
            bar = r["bars"] and song["sections"][rows.index(r)]["bar_index"][0] + 1
            notes.append(f"Key: the {r['label']} at {mmss(r['start'])} (bar {bar}) reads {r['key']} "
                         f"({r['key_votes']}/4 profiles) vs {gk} for the song — a modulation, or a wobble.")
    prof = song.get("key", {}).get("essentia_profiles", {})
    if len({v["key"] for v in prof.values()}) > 2:
        notes.append(f"Key is ambiguous across profiles: {', '.join(sorted({v['key'] for v in prof.values()}))}.")

    # tempo drift: median beat interval per section (16-beat windows jitter by +-4 BPM on a gridded track)
    b = np.asarray(song["beats"])
    st = [(r, 60.0 / np.median(np.diff(b[(b >= r["start"]) & (b < r["end"])]))) for r in rows
          if ((b >= r["start"]) & (b < r["end"])).sum() > 8]
    if st and max(t for _, t in st) - min(t for _, t in st) > 1.0:
        notes.append("Tempo differs between sections: " + ", ".join(f"{r['label']} {mmss(r['start'])} {t:.1f}"
                                                                     for r, t in st) + " BPM.")
    m["tempo_bpm"] = song["tempo_bpm"]
    m["key"] = gk

    print(f"[mix_notes] {os.path.basename(wav)}: {m['lufs']:.1f} LUFS, {tp:+.1f} dBTP, {song['tempo_bpm']} BPM, key {gk}")
    print(f"{'section':10} {'start':>7} {'bars':>4} {'LUFS':>6} {'vox-mix':>8}  key")
    for r in rows:
        print(f"{r['label']:10} {mmss(r['start']):>7} {r['bars']:>4} {r['lufs']:>6} {r['vocal_rel_db']:>8}  "
              f"{r['key']} ({r['key_votes']}/4)")
    print("\nNotes (heuristics — his ear decides):")
    for i, n in enumerate(notes, 1):
        print(f" {i}. {n}")
    if a.json:
        json.dump({"measures": m, "sections": rows, "notes": notes}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
