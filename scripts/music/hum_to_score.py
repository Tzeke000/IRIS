#!/usr/bin/env python3
"""hum_to_score.py — a hummed/sung idea -> MIDI + sheet music (PDF + PNG) for the riff notebook.

    ~/venvs/musicai/bin/python -I scripts/music/hum_to_score.py HUM.(wav|ogg|m4a) OUTDIR [--bpm 100] [--title "riff 3"]

Pitch = torchcrepe (reuses analyze_song.run_crepe/contour_to_notes: monophonic, right for a voice), notes quantised to
16ths with music21, key guessed by music21 (Krumhansl), engraved by LilyPond 2.24 (~/opt/lilypond, via musicxml2ly).
Writes OUTDIR/<name>.mid, .musicxml, .ly, .pdf, .png and prints the note names. No --bpm => guessed from note spacing.
"""
import argparse
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze_song import contour_to_notes, notes_to_midi, run_crepe  # noqa: E402

LILY_BIN = "/home/iris/opt/lilypond/lilypond-2.24.4/bin"


def guess_bpm(notes):
    # one hummed note ~ one beat is the common case; fold the median onset gap into 60-140 BPM
    ioi = np.diff([n[0] for n in notes])
    if not len(ioi):
        return 100.0
    bpm = 60.0 / float(np.median(ioi))
    while bpm < 60:
        bpm *= 2
    while bpm > 140:
        bpm /= 2
    return round(bpm)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audio")
    ap.add_argument("outdir")
    ap.add_argument("--bpm", type=float, default=0)
    ap.add_argument("--title", default="")
    a = ap.parse_args()
    import music21 as m21

    os.makedirs(a.outdir, exist_ok=True)
    name = os.path.splitext(os.path.basename(a.audio))[0]
    base = os.path.join(os.path.abspath(a.outdir), name)
    wav = base + ".16k.wav"   # crepe wants 16 kHz mono; ffmpeg also takes Discord voice notes (ogg/m4a)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.audio, "-ac", "1", "-ar", "16000", wav], check=True)
    notes, _ = contour_to_notes(*run_crepe(wav, "cpu", "full"))
    os.remove(wav)
    if not notes:
        sys.exit("no voiced notes found")
    bpm = a.bpm or guess_bpm(notes)
    notes_to_midi(notes, base + ".mid", bpm, name=name)

    t0, q = notes[0][0], bpm / 60.0   # seconds -> quarter notes, first note on beat 1
    part = m21.stream.Part()
    for s, e, p, _ in notes:
        part.insert((s - t0) * q, m21.note.Note(p, quarterLength=max(0.25, (e - s) * q)))
    part = part.quantize((4,), processOffsets=True, processDurations=True, inPlace=False)
    key = part.analyze("key")
    part.insert(0, key)
    part.insert(0, m21.tempo.MetronomeMark(number=bpm))
    score = m21.stream.Score([part])
    score.metadata = m21.metadata.Metadata(title=a.title or name, composer=" ")   # else "Music21 Fragment"/"Music21"
    score.makeNotation(inPlace=True)
    score.write("musicxml", base + ".musicxml")
    subprocess.run([f"{LILY_BIN}/musicxml2ly", "-o", base + ".ly", base + ".musicxml"], check=True,
                   stderr=subprocess.DEVNULL)
    ly = open(base + ".ly").read()   # musicxml2ly repeats work-title as a subtitle
    open(base + ".ly", "w").write("\n".join(x for x in ly.split("\n") if not x.strip().startswith("subtitle")))
    for fmt in ("--pdf", "--png"):
        subprocess.run([f"{LILY_BIN}/lilypond", fmt, "-dresolution=110", "-o", base, base + ".ly"], check=True,
                       stderr=subprocess.DEVNULL)
    names = [m21.pitch.Pitch(midi=p).nameWithOctave for _, _, p, _ in notes]
    print(f"[hum_to_score] {len(notes)} notes @ {bpm:g} BPM, key {key}: {' '.join(names)}")
    print(f"[hum_to_score] wrote {base}.mid .musicxml .ly .pdf .png")


if __name__ == "__main__":
    main()
