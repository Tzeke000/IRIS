"""Cut footage to music: every cut lands on a downbeat (Zeke's music-scene rule), shots start at a scene change.

usage: /home/iris/venvs/iris-v100/bin/python scripts/video_edit/beat_cut.py MUSIC.wav [CLIP1 CLIP2 ... | --shots shots.json] --out out.mp4
         [--map song_map.json] [--bars 1] [--from 0] [--dur 30] [--size 1920x1080] [--fps 30] [--shots shots.json]
Downbeats: --map (analyze_song.py output) or beat_this run in the musicai venv. Shots: PySceneDetect scene starts,
taken round-robin across clips (first scene of each clip whose length fits the slot). --shots JSON = list of
{"video","in"} (e.g. highlights.py output) to choose the shots yourself; slot lengths still come from the downbeats.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

MUSICAI = "/home/iris/venvs/musicai/bin/python"
MUSIC_DIR = Path(__file__).resolve().parents[1] / "music"


def downbeats(music: str, mp: str) -> list[float]:
    if mp:
        return json.loads(Path(mp).read_text())["downbeats"]
    code = ("import sys,json; sys.path.insert(0, sys.argv[1]); from analyze_song import run_beats; "
            "print(json.dumps([float(x) for x in run_beats(sys.argv[2], 'cpu')[1]]))")
    out = subprocess.run([MUSICAI, "-I", "-c", code, str(MUSIC_DIR), music], check=True, capture_output=True, text=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def scenes(video: str) -> list[tuple[float, float]]:
    from scenedetect import ContentDetector, SceneManager, open_video
    v = open_video(video)
    sm = SceneManager()
    sm.add_detector(ContentDetector())
    sm.detect_scenes(v, show_progress=False)
    sl = sm.get_scene_list()
    return [(s.get_seconds(), e.get_seconds()) for s, e in sl] or [(0.0, v.duration.get_seconds())]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("music")
    ap.add_argument("clips", nargs="*", help="videos (not needed with --shots)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--map", default="")
    ap.add_argument("--bars", type=int, default=1, help="bars per shot")
    ap.add_argument("--from", dest="t0", type=float, default=0.0, help="music start (snapped to the next downbeat)")
    ap.add_argument("--dur", type=float, default=30.0)
    ap.add_argument("--size", default="1920x1080")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--shots", default="")
    a = ap.parse_args()

    db = [t for t in downbeats(a.music, a.map) if t >= a.t0 - 1e-3]
    db = [t for t in db[:: a.bars] if t <= db[0] + a.dur]
    # cut points on the frame grid, relative to the first downbeat (integer frames => no drift)
    fr = [round((t - db[0]) * a.fps) for t in db]
    slots = [(f1 - f0) / a.fps for f0, f1 in zip(fr, fr[1:])]
    if a.shots:
        pool = [(s["video"], float(s["in"]), float("inf")) for s in json.loads(Path(a.shots).read_text())]
    else:
        per = [[(c, s, e) for s, e in scenes(c)] for c in a.clips]
        pool = [x for grp in zip(*per) for x in grp] + [x for grp in per for x in grp[min(map(len, per)):]]
    shots, k = [], 0
    for d in slots:   # next shot (cycling) long enough for this slot
        for j in range(len(pool)):
            v, s, e = pool[(k + j) % len(pool)]
            if e - s >= d - 1e-3:
                shots.append((v, s, d))
                k = (k + j + 1) % len(pool)
                break
        else:
            raise SystemExit(f"no shot >= {d:.2f}s; use --bars 1 or longer clips")
    W, H = a.size.split("x")
    vids = sorted({v for v, _, _ in shots})
    inputs = [x for v in vids for x in ("-i", v)] + ["-ss", f"{db[0]:.3f}", "-i", a.music]
    f = "".join(f"[{vids.index(v)}:v]trim=start={s:.3f}:duration={d:.4f},setpts=PTS-STARTPTS,fps={a.fps},"
                f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[s{i}];"
                for i, (v, s, d) in enumerate(shots))
    f += "".join(f"[s{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0[v]"
    total = fr[-1] / a.fps
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", f, "-map", "[v]", "-map", f"{len(vids)}:a",
                    "-t", f"{total:.3f}", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-b:a", "192k", "-movflags", "+faststart", a.out], check=True)
    cuts = [round(t - db[0], 3) for t in db[1:-1]]
    Path(a.out + ".cuts.json").write_text(json.dumps({"music_from": db[0], "cuts": cuts,
                                                      "shots": [{"video": v, "in": s, "dur": d} for v, s, d in shots]}))
    print(f"[beat_cut] {a.out}: {len(shots)} shots, {total:.2f}s, cuts on downbeats at {cuts[:6]}...")


if __name__ == "__main__":
    main()
