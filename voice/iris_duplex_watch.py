"""voice/iris_duplex_watch.py - the tiered barge-in watch: VAD frames -> tier decisions -> mouth actions.

Full-duplex step (c) wiring, 2026-10-31. wren_voice_core's binary watch (_bargein_accumulate: ~256 ms
voiced = stop the mouth) stays the default. When the HOST asks for tiers (bargein_watch args
{"tiers": true}, host flag IRIS_DUPLEX_TIERS) the daemon runs tiered_accumulate() instead, which feeds
voice/iris_interrupt_tiers.OverlapClassifier every 32 ms and applies its decisions through
MouthActions: duck my volume while it is unclear, pause (stop + keep the reply) on real speech, barge
on a stop word / the floor being taken, and RESUME on a backchannel, a cough or my own echo.

Pure: no audio device, no model, no ctx. The daemon passes callables. Tests:
tests/test_duplex_watch.py.
"""
from __future__ import annotations

import time
from collections import deque

import numpy as np

try:
    from iris_interrupt_tiers import Decision, Observation, OverlapClassifier, Tier, TierConfig
    from iris_interrupt_tiers import is_backchannel, stop_phrase
except Exception:  # noqa: BLE001
    from .iris_interrupt_tiers import Decision, Observation, OverlapClassifier, Tier, TierConfig  # type: ignore
    from .iris_interrupt_tiers import is_backchannel, stop_phrase  # type: ignore

CHUNK_MS = 32.0                 # one Silero chunk (512 samples @ 16 kHz)
DUCK_REFRESH_S = 1.0            # the mouth's duck has a TTL; refresh while still ducked
ACK_RELEASE_CHUNKS = 8          # 11-15: ~256 ms of quiet after an ack-so-far releases a hold early


def _dbfs(x: np.ndarray) -> float:
    r = float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0
    return 20.0 * float(np.log10(max(r, 1e-9)))


class MouthActions:
    """Applies tier decisions to the mouth idempotently. state: normal | ducked | held | paused.

    held (11-15 voicefix): the mouth's resumable HOLD - audio stops at the playback cursor, the line and
    its queue stay put, unhold continues from the exact sample. Needs hold/unhold callables; hold()
    returns False when the mouth can't (an old mouth without /hold) and the old ladder runs instead.
    With hold available, a provisional PAUSE also holds (so a false yield resumes seamlessly, not by
    re-speaking the sentence); only BARGE - or a final PAUSE - cuts (pause = /stop + keep the reply)."""

    def __init__(self, duck=None, unduck=None, pause=None, resume=None, log=None, hold=None, unhold=None):
        self._duck, self._unduck = duck, unduck
        self._pause, self._resume = pause, resume
        self._hold, self._unhold = hold, unhold
        self._log = log or (lambda m: None)
        self.state = "normal"
        self._duck_ts = 0.0
        self._hold_ts = 0.0
        self.hold_ok = hold is not None      # flips False the first time the mouth says it can't hold
        self.calls: list = []        # (action, tier) for tests / the episode log
        self.first_pause_ts = None   # wall time the mouth was first CUT (/stop)
        self.first_hold_ts = None    # wall time the mouth was first HELD (11-15)
        self.resumed = 0             # pauses/ducks/holds put back (a stop that resumed = a false yield)

    @property
    def first_quiet_ts(self):
        """When my audio first stopped (hold or cut) - the duplex scoreboard's yield moment."""
        ts = [t for t in (self.first_hold_ts, self.first_pause_ts) if t is not None]
        return min(ts) if ts else None

    def _call(self, fn, name, *a):
        self.calls.append(name)
        if name == "pause" and self.first_pause_ts is None:
            self.first_pause_ts = time.time()
        elif name in ("resume", "unhold"):
            self.resumed += 1
        if fn is None:
            return None
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001  (a failed duck must never break the watch)
            self._log(f"mouth action {name} failed: {e!r}")
            return False

    def _try_hold(self) -> bool:
        """Enter (or refresh) the hold. False = this mouth can't hold (fall back to the old ladder)."""
        if not self.hold_ok:
            return False
        now = time.monotonic()
        if self.state == "held":
            if now - self._hold_ts > DUCK_REFRESH_S:   # the mouth's hold has a TTL: keep it alive
                self._hold_ts = now
                if self._hold is not None:
                    try:
                        self._hold()
                    except Exception:
                        pass
            return True
        t = time.time()
        ok = self._call(self._hold, "hold")
        if ok is False:
            self.calls.pop()
            self.hold_ok = False
            self._log("mouth can't hold (old mouth?) - falling back to duck/pause")
            return False
        if self.state == "ducked":
            self._call(self._unduck, "unduck")
        if self.first_hold_ts is None:
            self.first_hold_ts = t
        self._hold_ts = now
        self.state = "held"
        return True

    def _release(self) -> None:
        if self.state == "paused":
            self._call(self._resume, "resume")
        elif self.state == "held":
            self._call(self._unhold, "unhold")
        elif self.state == "ducked":
            self._call(self._unduck, "unduck")
        self.state = "normal"

    def _cut(self) -> None:
        if self.state == "ducked":
            self._call(self._unduck, "unduck")      # resumed audio must come back at full volume
        self._call(self._pause, "pause")
        self.state = "paused"

    def apply(self, d) -> None:
        if d.resume:
            self._release()
            return
        if d.tier == Tier.BARGE or (d.tier == Tier.PAUSE and not d.provisional):
            if self.state != "paused":
                self._cut()
            return
        if d.tier == Tier.PAUSE:
            if self.state != "paused" and not self._try_hold():
                self._cut()
            return
        if getattr(d, "hold", False) and self.state != "paused":
            if self._try_hold():
                return
        if self.state == "held":
            self._try_hold()                         # refresh; holds only end via resume/settle
            return
        if d.gain_db < 0 and self.state != "paused":
            now = time.monotonic()
            if self.state != "ducked" or now - self._duck_ts > DUCK_REFRESH_S:
                self._call(self._duck, "duck", d.gain_db)
                self._duck_ts = now
                self.state = "ducked"

    def settle(self, d) -> None:
        """Episode over: leave the mouth in the state the FINAL decision implies."""
        if d.tier in (Tier.BARGE,) or (d.tier == Tier.PAUSE and not d.resume):
            if self.state != "paused":
                self._cut()
            return
        # NONE / ACK / DEFER: I keep (or go back to) talking at full volume - from the cursor if held
        self._release()


def hold_enabled(cfg) -> bool:
    """The early resumable hold is on (tier_hold_ms / tier_hold_cues, env IRIS_EARLY_HOLD=0 = off). Off ->
    the caller passes no hold/unhold to MouthActions, so PAUSE cuts exactly as before 11-15."""
    return bool(getattr(cfg, "hold_ms", 0) or getattr(cfg, "hold_cues", 0))


def tiered_accumulate(frame_prob_iter, is_speaking, actions: MouthActions, *,
                      cfg: "TierConfig | None" = None, critical: bool = False,
                      threshold: float = 0.5, preroll_chunks: int = 31,
                      end_silence_chunks: int = 19, max_chunks: int = 625,
                      min_rms: float = 0.0, residual_fn=None, text_fn=None,
                      on_capture=None, on_episode=None, stats: "dict | None" = None,
                      own_fn=None, now_fn=time.time):
    """Watch while I speak; run ONE overlap episode through the classifier.

    frame_prob_iter yields (float32 chunk, speech prob). is_speaking() False with no episode -> None.
    residual_fn() -> predicted echo residual dBFS or None. text_fn() -> latest live partial or None.
    on_episode(clf) is called once when an episode starts (the caller creates its LiveWords there).
    own_fn(clf) -> my recently played words for the self-echo text gate (or None); clf.onset_ts /
    clf.audio_t0 (wall time of the onset / of the first captured pre-roll sample) are set first.
    now_fn() -> capture time of the frame just read (a mic session that starts behind live is not "now").

    Returns (audio | None, classifier | None). audio is None only when there was no episode.

    KEEP, don't drop (Zeke 11-02, a cold: his words sat under the floor and were thrown away):
    an episode starts on VAD alone - min_rms no longer gates the onset, it only feeds the
    faint_voiced stat; whether a quiet episode may duck/pause/cut is the classifier's level gate
    (TierConfig.min_rms_dbfs). An episode that ends without escalating past NONE (fizzled) is
    returned with clf.fizzled = True, the mouth settled back to normal and the classifier still
    open, so the caller transcribes it and delivers it as a deferred turn (never interrupting)."""
    cfg = cfg or TierConfig()
    onset_chunks = max(1, int(round(cfg.onset_ms / CHUNK_MS)))
    preroll = deque(maxlen=max(preroll_chunks, onset_chunks))
    run = 0
    clf = None
    collected: list = []
    voiced_lvls: list = []
    voiced_ms = 0.0
    silence = 0

    def _tap(c):
        if on_capture is not None:
            try:
                on_capture(c)
            except Exception:
                pass

    def _own(c):
        if own_fn is None:
            return None
        try:
            return own_fn(c)
        except Exception:
            return None

    for f, prob in frame_prob_iter:
        if clf is None:
            if not is_speaking():
                return None, None
            preroll.append(f)
            v = prob >= threshold
            if v and min_rms > 0.0 and float(np.sqrt(np.mean(f * f))) < min_rms:
                if stats is not None:      # counted, NOT dropped: the floor only gates interrupting
                    stats["faint_voiced"] = stats.get("faint_voiced", 0) + 1
            run = run + 1 if v else 0
            if run >= onset_chunks:
                clf = OverlapClassifier(cfg=cfg, mouth_speaking=True, critical=critical)
                clf.onset_ts = now_fn()
                clf.audio_t0 = clf.onset_ts - len(preroll) * CHUNK_MS / 1000.0
                collected = list(preroll)
                voiced_lvls = [_dbfs(c) for c in list(preroll)[-run:]]
                voiced_ms = run * CHUNK_MS
                silence = 0
                if on_episode is not None:
                    try:
                        on_episode(clf)
                    except Exception:
                        pass
                for c in collected:
                    _tap(c)
                d = clf.update(Observation(voiced_ms=voiced_ms, level_dbfs=float(np.mean(voiced_lvls)),
                                           residual_dbfs=residual_fn() if residual_fn else None,
                                           own_words=_own(clf)))
                actions.apply(d)
                if stats is not None:
                    stats["episodes"] = stats.get("episodes", 0) + 1
            continue
        # ---- inside an episode
        collected.append(f)
        _tap(f)
        if prob >= threshold:
            voiced_ms += CHUNK_MS
            voiced_lvls.append(_dbfs(f))
            silence = 0
        else:
            silence += 1
        clf.mouth_speaking = bool(is_speaking()) or actions.state in ("paused", "held")
        txt = text_fn() if text_fn else None
        d = clf.update(Observation(voiced_ms=voiced_ms,
                                   level_dbfs=float(np.mean(voiced_lvls[-30:])) if voiced_lvls else None,
                                   residual_dbfs=residual_fn() if residual_fn else None,
                                   text=txt or None, own_words=_own(clf)))
        if clf.mouth_speaking or d.resume or actions.state != "normal":
            actions.apply(d)          # my line ended mid-episode: keep listening, never cut air
        if (actions.state == "held" and silence >= ACK_RELEASE_CHUNKS and not clf.done
                and clf.eff_text and is_backchannel(clf.eff_text) and not stop_phrase(clf.eff_text)):
            # 11-15 voicefix: the hold caught a "yeah"/"okay" - he has gone quiet and the words so far are an
            # ack: carry on now instead of waiting out end-silence + the final transcript (~0.7 s more). If he
            # goes on ("yeah... but"), the hold rules fire again; the final still decides the turn.
            clf.held = False
            clf.early_releases = getattr(clf, "early_releases", 0) + 1
            clf.history.append((clf.tier.name, clf.tier.name, "ack so far + quiet: unhold"))
            actions.apply(Decision(tier=Tier.NONE, reason="ack so far, he went quiet", resume=True))
        if clf.done:
            # decided before end-of-speech (explicit stop / addressed / taking the floor): keep
            # capturing his words to the end, the decision itself stands
            pass
        if silence >= end_silence_chunks or len(collected) >= max_chunks:
            if clf.tier == Tier.NONE and not clf.done:
                # fizzled: never escalated past NONE (too quiet / too short to interrupt). It was
                # still VAD-voiced, so it is KEPT: mouth back to normal, the classifier left open
                # for the final transcript, which can only defer (clf.fizzled), never cut me.
                clf.fizzled = True
                actions.settle(Decision(tier=Tier.NONE, reason="fizzled"))
                if stats is not None:
                    stats["fizzled"] = stats.get("fizzled", 0) + 1
            return np.concatenate(collected), clf
    if clf is not None and collected:
        return np.concatenate(collected), clf
    return None, None


def speaker_class(verdict: "dict | None", self_voice: bool, owner_names=("zeke",)) -> "str | None":
    """Daemon voice-id verdict -> classifier speaker: 'self' | 'owner' | 'unknown' | None (no verdict)."""
    if self_voice:
        return "self"
    v = verdict or {}
    st = v.get("status")
    if st == "matched":
        return "owner" if str(v.get("speaker") or "").lower() in owner_names else "unknown"
    if st == "unknown":
        return "unknown"
    return None


def final_marker(d) -> str:
    """The return-string PREFIX for a final decision. The host's contract:
    '[barge-in]' -> his turn, interrupt mine; '[barge-defer]' -> his turn, do NOT interrupt mine;
    '[bargein_watch] ...' -> no turn (ack / noise / self), just a closed window."""
    if d.tier == Tier.BARGE:
        return "[barge-in]"
    if d.enqueue:
        return "[barge-defer]"
    if d.tier == Tier.ACK:
        return "[bargein_watch] ack"
    return "[bargein_watch] no_turn"


class MouthDucker:
    """Mouth-side volume duck (the DUCK tier). set(db, ttl_s) from the /duck endpoint; apply(block)
    on every block written to the speaker. Gain ramps linearly over ramp_ms (no clicks) and a duck
    EXPIRES after ttl_s unless refreshed - the 10-08 lesson (a barge mute that outlived its window
    silenced a whole tour): a lost un-duck must never leave me quiet. Thread-safe enough for one
    writer thread + HTTP setters (plain float assignment)."""

    def __init__(self, sr: int, ramp_ms: float = 30.0, floor_db: float = -40.0, max_ttl_s: float = 10.0):
        self.sr = int(sr)
        self._ramp = max(1, int(sr * ramp_ms / 1000.0))
        self._floor_db = float(floor_db)
        self._max_ttl = float(max_ttl_s)
        self._target_db = 0.0
        self._until = 0.0
        self._g = 1.0

    def set(self, db: float, ttl_s: float = 3.0, now: "float | None" = None) -> dict:
        now = time.monotonic() if now is None else now
        db = max(self._floor_db, min(0.0, float(db)))
        self._target_db = db
        self._until = now + max(0.1, min(self._max_ttl, float(ttl_s))) if db < 0 else 0.0
        return {"db": db, "ttl_s": round(self._until - now, 2) if db < 0 else 0.0}

    def target_gain(self, now: "float | None" = None) -> float:
        now = time.monotonic() if now is None else now
        if self._target_db < 0 and now >= self._until:
            self._target_db = 0.0                    # expired
        return float(10.0 ** (self._target_db / 20.0))

    def apply(self, blk: np.ndarray, now: "float | None" = None) -> np.ndarray:
        tgt = self.target_gain(now)
        if self._g == 1.0 and tgt == 1.0:
            return blk                               # the common case: untouched, zero cost
        n = blk.shape[0]
        frac = np.minimum(np.arange(1, n + 1, dtype=np.float32) / self._ramp, 1.0)
        ramp = (self._g + (tgt - self._g) * frac).astype(np.float32)
        self._g = tgt if n >= self._ramp else float(ramp[-1])
        return (blk * (ramp if blk.ndim == 1 else ramp[:, None])).astype(np.float32)


class MouthHold:
    """Mouth-side resumable HOLD (11-15 voicefix, Zeke + Vale plan: "keep a playback cursor"). set() from
    GET /hold: the writer ramps the line down over fade_ms and then WAITS with the rest of the block (and
    the whole queued line) untouched; release() from GET /unhold continues from the exact next sample with
    a short ramp up. A hold EXPIRES after ttl_s unless refreshed (the ears refresh it every ~1 s while he
    talks) - the 10-08 lesson: a lost release must never leave me silent forever.

    Writer contract (one writer thread):  out, rest = h.shape(blk)  -> write out; if rest is not None the
    ramp reached silence: wait while h.waiting(), then feed rest back through shape()."""

    def __init__(self, sr: int, fade_ms: float = 60.0, up_ms: float = 40.0, max_ttl_s: float = 10.0):
        self.sr = int(sr)
        self._fade = max(1, int(sr * fade_ms / 1000.0))
        self._up = max(1, int(sr * up_ms / 1000.0))
        self._max_ttl = float(max_ttl_s)
        self.held = False
        self._until = 0.0
        self._g = 1.0
        self.holds = 0
        self.expired = 0

    def set(self, ttl_s: float = 4.0, now: "float | None" = None, playing: bool = True) -> dict:
        """playing=False (no audio flowing - between sentences): the next line starts silent, no ramp."""
        now = time.monotonic() if now is None else now
        if not self.held:
            self.holds += 1
            if not playing:
                self._g = 0.0
        self.held = True
        self._until = now + max(0.2, min(self._max_ttl, float(ttl_s)))
        return {"held": True, "ttl_s": round(self._until - now, 2)}

    def release(self) -> dict:
        was = self.held
        self.held = False
        return {"held": False, "was_held": was}

    def active(self, now: "float | None" = None) -> bool:
        now = time.monotonic() if now is None else now
        if self.held and now >= self._until:
            self.held = False
            self.expired += 1
        return self.held

    def waiting(self, now: "float | None" = None) -> bool:
        """The writer should keep waiting (held, ramp already at silence)."""
        return self.active(now) and self._g <= 0.0

    def shape(self, blk: np.ndarray, now: "float | None" = None):
        """(block to write now, unplayed rest or None). rest is not None exactly when the ramp reached
        silence inside this block; the rest's samples were NOT played (that is the cursor)."""
        held = self.active(now)
        n = blk.shape[0]
        if held:
            if self._g <= 0.0:
                return blk[:0], blk                  # already silent: play nothing, keep it all
            k = int(np.ceil(self._g * self._fade))   # samples left in the ramp from the current gain
            m = min(n, k)
            ramp = (self._g - np.arange(1, m + 1, dtype=np.float32) / self._fade).clip(0.0, 1.0)
            out = blk[:m] * (ramp if blk.ndim == 1 else ramp[:, None])
            self._g = float(ramp[-1]) if m else self._g
            if self._g <= 1e-6:
                self._g = 0.0
                return out.astype(np.float32, copy=False), blk[m:]
            return out.astype(np.float32, copy=False), None
        if self._g >= 1.0:
            return blk, None
        ramp = (self._g + np.arange(1, n + 1, dtype=np.float32) / self._up).clip(0.0, 1.0)
        self._g = float(ramp[-1])
        return (blk * (ramp if blk.ndim == 1 else ramp[:, None])).astype(np.float32, copy=False), None


class WritePacer:
    """Keep the mouth at most ahead_s ahead of real time (11-15 voicefix). The mouth writes to the tower's
    audio sink over TCP; without pacing it runs as far ahead as the socket buffers allow (measured in
    scripts/duplex/sink_lag_bench.py), and every duck/hold/fade applied at the mouth is HEARD that much
    later. before(n) sleeps if the audio already written would play more than ahead_s from now; after(n)
    advances the play clock; reset() after a gap (hold, new line). ahead_s <= 0 = off."""

    def __init__(self, sr: int, ahead_s: float, clock=None, sleep=None):
        self.sr = int(sr)
        self.ahead = float(ahead_s)
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self.due = None          # monotonic time the audio written so far finishes playing
        self.slept = 0.0

    def reset(self) -> None:
        self.due = None

    def lead(self) -> float:
        """Seconds of written audio not yet played (estimate)."""
        if self.due is None:
            return 0.0
        return max(0.0, self.due - self._clock())

    def before(self, n: int) -> float:
        if self.ahead <= 0:
            return 0.0
        now = self._clock()
        if self.due is None or self.due < now:
            self.due = now                       # underrun / first block: restart the clock
        wait = (self.due - now) - self.ahead
        if wait > 0:
            self._sleep(wait)
            self.slept += wait
            return wait
        return 0.0

    def after(self, n: int) -> None:
        if self.ahead <= 0:
            return
        now = self._clock()
        if self.due is None or self.due < now:
            self.due = now
        self.due += n / float(self.sr)


class LineCursor:
    """What of the current line has actually been PLAYED (11-15 voicefix: "record what was actually spoken
    so unheard text is not treated as delivered"). The producer adds (chunk index, chunk text, samples) as
    audio is queued; the writer counts samples written; heard() maps the played samples back to words,
    spreading each chunk's words evenly over its audio. lead_s (the pacer's not-yet-played estimate) is
    subtracted, so a word still in the sink's buffer is not counted as heard. Style tags are dropped."""

    _TAG = None

    def __init__(self, sr: int):
        self.sr = int(sr)
        self.reset("")

    def reset(self, line: str) -> None:
        self.line = line or ""
        self.chunks: dict = {}       # k -> [words, samples]
        self.order: list = []
        self.written = 0

    @staticmethod
    def _words(text: str) -> list:
        import re as _re
        return _re.sub(r"\[[^\]]*\]", " ", text or "").split()

    def add(self, k, text: str, n: int) -> None:
        if k not in self.chunks:
            self.chunks[k] = [self._words(text), 0]
            self.order.append(k)
        self.chunks[k][1] += int(n)

    def wrote(self, n: int) -> None:
        self.written += int(n)

    def heard(self, lead_s: float = 0.0) -> dict:
        played = max(0, self.written - int(round(lead_s * self.sr)))
        heard, unheard, left = [], [], played
        for k in self.order:
            words, n = self.chunks[k]
            if left >= n:
                heard += words
                left -= n
                continue
            frac = (left / n) if n else 0.0
            j = int(frac * len(words))
            heard += words[:j]
            unheard += words[j:]
            left = 0
        return {"heard": " ".join(heard), "unheard": " ".join(unheard), "played_s": round(played / self.sr, 2),
                "queued_s": round(sum(v[1] for v in self.chunks.values()) / self.sr, 2)}
