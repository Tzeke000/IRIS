#!/home/iris/venvs/iris-v100/bin/python
"""tiktok_sync.py — line a video up with an artist's OFFICIAL TikTok sound (12-21, Zeke: "make sure the TikTok sound
is actually in time with the visuals").  TikTok's official sound is only a ~60 s piece of the song (the distributor
picks which); this finds which piece, by cross-correlating TikTok's own audio file against the master.

  tiktok_sync.py SONG.wav SOUND_LINK                         → where the TikTok sound sits in the song
  tiktok_sync.py SONG.wav SOUND_LINK VIDEO OUT.mp4 [LEN]     → also cut VIDEO (any edit that carries the song as its
                                                               audio) so OUT starts exactly at the sound's 0:00
SOUND_LINK = the sound's "Copy link" (on the phone: sound page → Share → Copy link; `ph.py clip` prints it).
In TikTok then: pick that sound, leave its start at 0:00, Volume → Original 0.  Verified 12-21: residual 0.013 s.
"""
import subprocess, sys, tempfile, os
import numpy as np

SR = 4000
CLOAK = "/home/iris/venvs/cloak/bin/python"
FETCH = r"""
import sys, re, cloakbrowser
b = cloakbrowser.launch(headless=True); p = b.new_page()
p.goto(sys.argv[1], wait_until="networkidle", timeout=60000)
u = re.findall(r'https://[^"\'\s]*tiktokcdn[^"\'\s]*/obj/tos-[^"\'\s]*', p.content()); b.close()
print(u[0] if u else "")
"""

def pcm(path, start=0.0, dur=None):
    cmd = ["ffmpeg", "-v", "error", "-ss", str(start), "-i", path] + (["-t", str(dur)] if dur else []) + \
          ["-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)

def where(hay, needle):
    """Seconds into HAY where NEEDLE starts, and how sure (peak / median — >20 is a clean match)."""
    n = len(hay) + len(needle)
    r = np.fft.irfft(np.fft.rfft(hay, n) * np.conj(np.fft.rfft(needle, n)), n)[:len(hay)]
    return r.argmax() / SR, r.max() / np.median(np.abs(r))

def main(song, link, video=None, out=None, length=None):
    url = subprocess.run([CLOAK, "-c", FETCH, link], capture_output=True, text=True, timeout=120).stdout.strip()
    if not url: sys.exit("✗ no audio URL on the sound page (TikTok changed its page?)")
    snd = os.path.join(tempfile.mkdtemp(), "sound.m4a")
    subprocess.run(["curl", "-sL", "-A", "Mozilla/5.0", "-o", snd, url], check=True)
    master, sound = pcm(song), pcm(snd)
    start, conf = where(master, sound[:8 * SR])
    print(f"TikTok sound = song {start:.2f}–{start + len(sound) / SR:.2f} s (match {conf:.0f}×)")
    if conf < 20: sys.exit("✗ weak match — is this the right song?")
    if not video: return
    voff, _ = where(master, pcm(video, 0, 8))              # where the video's own audio sits in the song
    ss = start - voff
    if ss < 0: sys.exit(f"✗ video starts at song {voff:.2f} s, after the sound starts — needs an earlier edit")
    length = float(length or min(len(sound) / SR, 59))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{ss:.3f}", "-i", video, "-t", str(length),
                    "-vf", f"fade=t=out:st={length - 0.5}:d=0.5", "-af", f"afade=t=out:st={length - 1}:d=1",
                    "-c:v", "libx264", "-crf", "18", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out],
                   check=True)
    resid, _ = where(sound, pcm(out, 0, 8))
    print(f"✓ {out}: {length:.1f} s, starts {resid:.3f} s into the TikTok sound (≤0.03 = in sync)")

if __name__ == "__main__":
    if len(sys.argv) < 3: sys.exit(__doc__)
    main(*sys.argv[1:])
