"""voice/iris_interrupt_tiers.py - what to DO when someone talks while my mouth is busy.

Full-duplex step (c), 2026-10-31 (V3 spec section 4: "Differentiate a brief acknowledgment, a helpful
interjection, playback duck/pause, full barge-in, and defer-until-safe. Explicit stop commands receive
high priority; avoid interrupting for every ambient sound.")

Today the room barge (wren_voice_core._bargein_accumulate) is binary: ~256 ms of VAD-voiced audio
above an rms floor = stop the mouth, then the host interrupt()s the turn. A "mm-hm" or a cough cuts
me off, and the false-barge restore only puts the reply back if whisper hears NOTHING - a "yeah"
becomes a whole new voice turn. This module is the decision layer that replaces that single
threshold. It is PURE: no audio, no I/O, no clock of its own; the caller feeds observations as they
arrive (every VAD chunk, every live-words partial, the voiceprint verdict, the final transcript).

Tiers (escalate only while he is still talking; EVERY decision before the final transcript is
provisional - the mouth may duck/pause, but only the FINAL observation (full words + the voiceprint
verdict, which needs the whole utterance) commits BARGE vs DEFER vs ACK, and it may resolve down):
  NONE   - nothing to do (not speech, too faint over my own echo residual, my own voice, mouth idle)
  ACK    - a backchannel ("mm-hm", "yeah", "right"): keep talking at full volume, no new turn;
           the words are logged as an acknowledgement
  DUCK   - something is starting and I don't know what yet: drop my volume (~-12 dB) and keep going
  PAUSE  - real speech: stop the mouth but KEEP the rest of the reply (resume if it was nothing)
  BARGE  - he is taking the floor: stop the mouth, drop the rest, interrupt the turn, his words next
  DEFER  - speech that must not steer me right now (an unverified speaker, or a critical line I am
           in the middle of): duck under it, finish, then hand it over as a queued (fenced) turn

Priority rules (in order):
  1. self-voice verdict (voiceprint says the speech is ME) -> NONE, whatever else is true
  2. explicit stop phrase ("stop", "wait", "hold on", "Iris stop", ...) -> BARGE for the owner /
     unchecked speaker, PAUSE for an unverified one (stopping my mouth is always safe; letting a
     stranger steer my cognition is not)
  3. not enough evidence (speech too short, or not loud enough over the predicted echo residual)
     -> NONE (ambient noise, a door, the TV under my voice never trigger)
  4. unverified speaker -> at most DUCK while speaking, DEFER once it is clearly speech
  5. critical line in progress -> at most DUCK, then DEFER
  6. backchannel text -> ACK (a short "yeah" never cuts me off)
  7. addressed to me ("Iris, ...") with real words -> BARGE
  8. word evidence (11-15, duplex borrow #1): a partial holding >= pause_words real words that are
     not backchannel/hesitation tokens and not my own echoed words -> PAUSE at once (instead of
     waiting for pause_ms). tier_pause_words=0 or env IRIS_YIELD_ON_WORDS=0 turns it off.
  9. duration ladder: >= duck_ms DUCK, >= pause_ms PAUSE, >= barge_ms or a final with >=
     barge_words real words -> BARGE

Self-echo text gate (11-15, duplex borrow #3): the mouth knows what it played and when. The caller
passes my recently played words (Observation.own_words, see own_words_window); runs of heard tokens
that match them are subtracted before ANY text rule runs. Heard text that is entirely my own words is
my echo -> NONE. A lone matched word is only treated as echo provisionally (a one-word answer that
repeats my option - "blue?" "blue" - is kept at the final), and an owner voiceprint at the final
always keeps the raw words. tier_self_echo=0 turns it off.

Keep rules (Zeke 11-02, "you should ALWAYS be listening no matter what if my mic is unmuted"; he had
a cold, his voice sat under the floor, and "No." / "No, no hints" were transcribed then thrown away):
  - the level floor decides whether to INTERRUPT, never whether to KEEP. An episode that never got
    loud enough, or fizzled before escalating, still resolves on its final transcript - a would-be
    BARGE becomes DEFER (his words are a turn, my reply is not cut).
  - the mouth going idle mid-episode does not close it (that dropped his answer as I finished).
  - question=True (my current/just-finished line asked something): a backchannel-shaped reply
    ("yes", "yeah", "okay") is his ANSWER -> DEFER as a turn, not ACK. Hesitations stay ACK.

Everything tunable lives in TierConfig so the daemon can hot-read voice_control.json.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import IntEnum
from functools import lru_cache


class Tier(IntEnum):
    NONE = 0
    ACK = 1
    DUCK = 2
    DEFER = 3
    PAUSE = 4
    BARGE = 5


# Backchannels: whole-utterance tokens only ("yeah" is an ack; "yeah but wait" is not).
BACKCHANNEL = {
    "mm", "mhm", "mmhm", "mm-hm", "mm-hmm", "mmhmm", "hmm", "hm", "uh-huh", "uhhuh", "uh", "huh",
    "yeah", "yea", "yep", "yup", "yes", "ya", "right", "ok", "okay", "k", "sure", "true", "totally",
    "nice", "cool", "wow", "oh", "ah", "ahh", "aha", "haha", "hah", "ha", "lol", "gotcha", "i see",
    "got it", "makes sense", "exactly", "indeed", "definitely", "for sure", "oh wow", "oh nice",
    "oh okay", "oh ok", "oh yeah", "yeah yeah", "mm yeah", "uh huh", "mm hmm", "mhmm", "alright",
    "all right", "interesting", "oh really", "really", "no way",
}

# Explicit stop: matched as a phrase at the START of what he said (or after my name) - "wait" in
# "I can't wait to see it" must not stop me.
STOP_PHRASES = (
    "stop", "stop it", "stop talking", "please stop", "wait", "wait wait", "hold on", "hang on",
    "hold up", "one sec", "one second", "just a sec", "just a second", "pause", "shush", "shh",
    "quiet", "be quiet", "shut up", "enough", "no no", "no stop", "no wait", "cancel", "never mind",
    "nevermind", "okay stop", "ok stop", "hey stop", "stop stop",
)
WAKE_NAMES = ("iris",)

# Correction cues (11-15 voicefix, Zeke + Vale plan): a word that, said over me, means he is pushing back -
# "no", "but", "actually", "wrong". Seen anywhere in the live partial (my echo subtracted) it HOLDs my mouth
# at once (a resumable pause, see Decision.hold) - long before the 2nd/3rd word or pause_ms. A hold is
# cheap: if the final turns out to be an ack the mouth resumes from the exact sample it stopped on.
HOLD_CUES = {
    "no", "nope", "nah", "wait", "but", "actually", "hold", "hang", "stop", "sorry", "wrong", "not",
    "isn't", "wasn't", "don't", "didn't", "doesn't", "hey", "however", "except", "incorrect",
}

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^a-z0-9' -]+")


def norm(text: str) -> str:
    t = _PUNCT.sub(" ", (text or "").lower().replace("’", "'"))
    t = t.replace("-", " ")
    return _WS.sub(" ", t).strip()


def _strip_name(t: str) -> "tuple[str, bool]":
    for n in WAKE_NAMES:
        for pre in (n + " ", "hey " + n + " ", "okay " + n + " ", "ok " + n + " "):
            if t.startswith(pre):
                return t[len(pre):], True
        if t == n:
            return "", True
    return t, False


def is_backchannel(text: str) -> bool:
    t = norm(text)
    if not t:
        return False
    if t in BACKCHANNEL or t.replace(" ", "-") in BACKCHANNEL or t.replace(" ", "") in BACKCHANNEL:
        return True
    # "yeah yeah yeah", "mm mm", "okay okay": repeats of one backchannel token
    toks = t.split()
    return len(toks) <= 4 and all(w in BACKCHANNEL for w in toks)


def stop_phrase(text: str) -> "str | None":
    """The explicit stop phrase at the start of text (after an optional 'Iris,'), else None."""
    t, _named = _strip_name(norm(text))
    for p in sorted(STOP_PHRASES, key=len, reverse=True):
        if t == p or t.startswith(p + " "):
            return p
    return None


def addressed(text: str) -> bool:
    t = norm(text)
    return _strip_name(t)[1] or any(re.search(r"\b" + n + r"\b", t) for n in WAKE_NAMES)


# Pure hesitation: never an answer, even right after I asked something ("Oh." / "Um.").
HESITATION = {"uh", "um", "umm", "er", "erm", "hmm", "hm", "oh", "ah", "ahh", "huh", "mm"}


def is_hesitation(text: str) -> bool:
    toks = norm(text).split()
    return bool(toks) and all(w in HESITATION for w in toks)


def real_words(text: str) -> int:
    """Words that are not fillers/backchannel tokens."""
    return sum(1 for w in norm(text).split() if w not in BACKCHANNEL)


def yield_words(text: str) -> "list[str]":
    """The words that count as evidence he is taking the floor (duplex borrow #1): not a backchannel
    token ("yeah", "okay", "mm"), not a hesitation ("um", "er"). Apply subtract_own_words first."""
    return [w for w in norm(text).split() if w not in BACKCHANNEL and w not in HESITATION]


# ------------------------------------------------------------- self-echo text gate (borrow #3)

@lru_cache(maxsize=8192)
def _tok_match(a: str, b: str) -> bool:
    """Same word, allowing ASR garble on longer words ("lighthouse"/"light house" stays a miss,
    "remember"/"remembered", "tracked"/"track" match)."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 3:
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.75


def own_echo_mask(heard: "list[str]", own: "list[str]", *, min_run: int = 2) -> "list[bool]":
    """True for each heard token that is my own echoed word.

    Order-preserving fuzzy LCS between what was heard and what I played; a matched token only counts
    as echo inside a RUN of >= min_run matches that are consecutive in both sequences (one garbled
    or dropped word tolerated on either side), so his own sentence that happens to share a few common
    words with mine ("the", "it", "one") keeps them. If EVERY heard token matched, the whole thing is
    echo whatever the run length (a lone "okay" right after I said "okay")."""
    n, m = len(heard), len(own)
    if not n or not m:
        return [False] * n
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            if _tok_match(heard[i], own[j]):
                L[i][j] = L[i + 1][j + 1] + 1
            else:
                L[i][j] = max(L[i + 1][j], L[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if _tok_match(heard[i], own[j]) and L[i][j] == L[i + 1][j + 1] + 1:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    mask = [False] * n
    if len(pairs) == n:
        return [True] * n
    runs, run = [], ([pairs[0]] if pairs else [])
    for p in pairs[1:] + [None]:
        if p is not None and p[0] - run[-1][0] <= 2 and p[1] - run[-1][1] <= 2:
            run.append(p)
            continue
        if len(run) >= min_run:
            runs.append(run)
        run = [p] if p is not None else []
    for run in runs:
        for hi, _ in run:
            mask[hi] = True
        # LCS ties pick the EARLIEST own match, which can strand a run's edge word on an older copy
        # ("the" of "on the north" matched to my first "the"): re-attach edge words next to the run
        (hi, oj), (he, oe) = run[0], run[-1]
        while hi > 0 and not mask[hi - 1] and any(
                0 <= oj - k < m and _tok_match(heard[hi - 1], own[oj - k]) for k in (1, 2)):
            k = next(k for k in (1, 2) if 0 <= oj - k < m and _tok_match(heard[hi - 1], own[oj - k]))
            hi, oj = hi - 1, oj - k
            mask[hi] = True
        while he + 1 < n and not mask[he + 1] and any(
                oe + k < m and _tok_match(heard[he + 1], own[oe + k]) for k in (1, 2)):
            k = next(k for k in (1, 2) if oe + k < m and _tok_match(heard[he + 1], own[oe + k]))
            he, oe = he + 1, oe + k
            mask[he] = True
    return mask


ECHO_RESIDUE_MIN_DROPPED = 3     # >= this many of my words dropped + <= 1 stray real word left = still echo


def subtract_own_words(text: str, own_words) -> "tuple[str, int]":
    """(text with my echoed words removed, how many tokens were removed). own_words: my played words
    in play order (strings or one text); see own_words_window."""
    toks = norm(text).split()
    if not toks or not own_words:
        return " ".join(toks), 0
    own = norm(own_words if isinstance(own_words, str) else " ".join(own_words)).split()
    mask = own_echo_mask(toks, own)
    kept = [t for t, e in zip(toks, mask) if not e]
    return " ".join(kept), len(toks) - len(kept)


def own_words_window(chunks, t_from: float, t_to: float, *, max_delay_s: float = 0.6,
                     rate_wps: float = 3.5, ahead_s: float = 0.5) -> "list[str]":
    """My words that could be echoing in heard audio captured between t_from and t_to.

    chunks: [(text, t_start, t_end | None)] - what the mouth played and when (t_end None = still
    playing). Word times are spread evenly over each chunk (or at rate_wps words/s from t_start
    while the end is unknown - a deliberately FAST rate, plus ahead_s of look-ahead, because a word
    missing from the window counts as HIS, while an extra one costs nothing unless he says it). A
    word played at t can be heard from t to t + max_delay_s (headset bleed, a VR player's open mic:
    Moshi's echo augmentation is 100-500 ms), so the window is [t_from - max_delay_s, t_to + ahead_s].
    Pure: the daemon (mouth chunk stamps) and the VR temple
    (per-speaker partials) both feed it."""
    out: list = []
    lo, hi = float(t_from) - float(max_delay_s), float(t_to) + float(ahead_s)
    for text, t0, t1 in chunks or ():
        words = norm(text or "").split()
        if not words or t0 is None:
            continue
        t0 = float(t0)
        if t1 is None or float(t1) <= t0:
            times = [t0 + (k + 0.5) / max(0.1, rate_wps) for k in range(len(words))]
        else:
            span = float(t1) - t0
            times = [t0 + span * (k + 0.5) / len(words) for k in range(len(words))]
        out.extend(w for w, t in zip(words, times) if lo <= t <= hi)
    return out


@dataclass
class TierConfig:
    onset_ms: int = 120          # voiced audio before anything at all happens (Silero chunk = 32 ms)
    duck_ms: int = 200           # -> DUCK (provisional; ~the old 256 ms barge debounce)
    pause_ms: int = 700          # -> PAUSE (stop the mouth, keep the reply)
    barge_ms: int = 1400         # -> BARGE on duration alone (no transcript needed)
    barge_words: int = 3         # a partial/final with this many real words -> BARGE
    backchannel_max_ms: int = 1300   # a backchannel longer than this is not a backchannel
    min_over_residual_db: float = 6.0  # near-end must beat the predicted echo residual by this much
    min_rms_dbfs: float = -34.0  # absolute floor (== BARGEIN_MIN_RMS 0.02) when no residual estimate
    duck_db: float = -12.0       # how much DUCK lowers my mouth
    pause_words: int = 2         # 11-15: this many real (non-backchannel, non-own) words -> PAUSE now; 0 = off
    self_echo: int = 1           # 11-15: subtract my own played words from heard text (0 = off)
    hold_ms: int = 500           # 11-15 voicefix: this much of HIS voiced speech (not my echo, partial not an
                                 # ack so far) -> HOLD the mouth (resumable pause, playback cursor kept); 0 = off
    hold_cues: int = 1           # 11-15 voicefix: a correction cue word in the partial -> HOLD at once (0 = off)
    self_echo_max_ms: int = 0    # cap on voiced time the gate may write off as my echo (0 = no cap): past
                                 # it the duration ladder counts again, so his voice MASKED by a loud echo
                                 # of mine (speakers, no AEC) still stops me eventually

    @classmethod
    def from_control(cls, ctl: "dict | None") -> "TierConfig":
        """voice_control.json overrides: keys tier_<field> (bad values are ignored)."""
        c = cls()
        for k, v in (ctl or {}).items():
            if k.startswith("tier_") and hasattr(c, k[5:]):
                try:
                    setattr(c, k[5:], type(getattr(c, k[5:]))(v))
                except (TypeError, ValueError):
                    pass
        if os.environ.get("IRIS_YIELD_ON_WORDS", "").strip() == "0":
            c.pause_words = 0            # env kill switch for the word-evidence yield
        if os.environ.get("IRIS_SELF_ECHO_GATE", "").strip() == "0":
            c.self_echo = 0
        if os.environ.get("IRIS_EARLY_HOLD", "").strip() == "0":
            c.hold_ms, c.hold_cues = 0, 0     # env kill switch for the early resumable hold
        return c


@dataclass
class Observation:
    """One update. Every field is optional - send what you have when you have it."""
    voiced_ms: "float | None" = None       # continuous voiced duration of THIS overlap so far
    level_dbfs: "float | None" = None      # near-end level of the voiced audio (after AEC)
    residual_dbfs: "float | None" = None   # predicted echo residual level right now (EchoGate)
    text: "str | None" = None              # live partial (or final) transcript of his words
    final: bool = False                    # text is the final transcript; voiced_ms is total
    speaker: "str | None" = None           # 'owner' | 'unknown' | 'self' | None (no verdict yet)
    ended: bool = False                    # end of speech detected (end-silence) without final text
    own_words: "list | None" = None        # my played words that may echo in this audio (own_words_window)


@dataclass
class Decision:
    tier: Tier
    reason: str
    provisional: bool = True               # may still be resolved (escalated or resolved down)
    resume: bool = False                   # PAUSE/DUCK resolved: put the reply back / unduck
    gain_db: float = 0.0                   # mouth gain to apply now (DUCK)
    interrupt_turn: bool = False           # tell the host to interrupt() cognition
    enqueue: bool = False                  # hand his words to cognition as a turn
    fenced: bool = False                   # ... as an UNVERIFIED-speaker (talk-only) turn
    ack_text: "str | None" = None
    hold: bool = False                     # 11-15: HOLD the mouth now (resumable pause at the playback
                                           # cursor) - provisional only; the final resumes or cuts


def hold_cue(text: str) -> "str | None":
    """The first correction cue word in text ("yeah but" -> 'but'), else None."""
    for w in norm(text).split():
        if w in HOLD_CUES:
            return w
    return None


@dataclass
class OverlapClassifier:
    """One overlap episode (from a VAD onset while I speak until his speech is resolved).

    mouth_speaking / critical are the CONTEXT: set them at construction or between updates.
    update() never de-escalates except through an explicit resolution (backchannel, self-voice,
    empty final), which returns resume=True so the caller can un-duck / restore the reply."""
    cfg: TierConfig = field(default_factory=TierConfig)
    mouth_speaking: bool = True
    critical: bool = False
    tier: Tier = Tier.NONE
    voiced_ms: float = 0.0
    text: str = ""
    speaker: "str | None" = None
    level_dbfs: "float | None" = None
    residual_dbfs: "float | None" = None
    history: list = field(default_factory=list)
    done: bool = False
    question: bool = False                 # my current/just-finished line ended with a question
    fizzled: bool = False                  # set by the watch: the episode ended without escalating
    mouth_seen: bool = False               # the mouth was speaking at some point in this episode
    loud_seen: bool = False                # the level gate passed at least once before the final
    own_words: list = field(default_factory=list)   # latest echo window of my played words
    echo_dropped: int = 0                  # tokens of the latest text removed as my own echo
    yield_rule: "str | None" = None        # which rule first stopped the mouth (scoreboard)
    yield_words_n: int = 0                 # real words in hand when the mouth was first stopped
    eff_text: str = ""                     # latest text with my echo subtracted
    held: bool = False                     # 11-15: the early resumable hold fired in this episode
    hold_rule: "str | None" = None         # why it fired (scoreboard)
    hold_vms: float = 0.0                  # his voiced ms when it fired
    echo_voiced_ms: float = 0.0            # voiced time that was my own echo (not counted as his)
    _echo_key: "tuple | None" = field(default=None, repr=False)
    _echo_val: tuple = field(default=("", 0), repr=False)

    def __post_init__(self):
        self.mouth_seen = bool(self.mouth_speaking)

    # ---------------------------------------------------------------- helpers
    def _loud_enough(self) -> bool:
        if self.level_dbfs is None:
            return True                      # no level info: duration/VAD alone decide
        if self.residual_dbfs is not None:
            return self.level_dbfs >= self.residual_dbfs + self.cfg.min_over_residual_db
        return self.level_dbfs >= self.cfg.min_rms_dbfs

    def _decide(self, tier: Tier, reason: str, *, final: bool = False, **kw) -> Decision:
        resume = kw.pop("resume", False)
        if not resume and tier < self.tier and not final:   # final decisions see everything: no hold
            tier, reason = self.tier, "hold " + self.tier.name + " (" + reason + ")"
        prev = self.tier
        self.tier = tier
        if tier in (Tier.PAUSE, Tier.BARGE) and prev < Tier.PAUSE and self.yield_rule is None:
            self.yield_rule = reason            # what first stopped my mouth (duplex scoreboard)
            self.yield_words_n = len(yield_words(self.eff_text)) if self.eff_text else 0
        d = Decision(tier=tier, reason=reason, provisional=not final, resume=resume, **kw)
        if tier == Tier.DUCK or (tier == Tier.DEFER and self.mouth_speaking):
            d.gain_db = self.cfg.duck_db
        if tier == Tier.BARGE:
            d.interrupt_turn = True
            d.enqueue = True
        if tier == Tier.DEFER and final:
            d.enqueue = True
            d.fenced = self.speaker not in ("owner", None)
        if final:
            self.done = True
        self.history.append((prev.name, tier.name, reason))
        return d

    # ---------------------------------------------------------------- main entry
    def update(self, obs: Observation) -> Decision:
        if self.done:
            return Decision(tier=self.tier, reason="episode closed", provisional=False)
        d = self._update(obs)
        if not d.provisional:
            d = self._keep_rules(d)
        else:
            d = self._hold_rules(d)
        return d

    def _hold_rules(self, d: Decision) -> Decision:
        """11-15 voicefix (Zeke + Vale plan: "separate the decision to pause speech from the decision to
        answer"): a provisional HOLD - stop my audio at the playback cursor WITHOUT deciding the turn.
        Fires on acoustic evidence (hold_ms of his voiced speech, my echo's share removed, partial not an
        ack so far) or a correction cue word in the partial. Once held, it stays held until the final
        (which resumes from the cursor: ack / noise / echo / defer, or cuts: barge) or an explicit resume.
        Never: when the mouth is idle, on a critical line, on my own voice/echo, or below the level gate."""
        c = self.cfg
        if d.resume:
            self.held = False
            return d
        if d.tier >= Tier.PAUSE:
            return d                          # already stopping (the actions layer may still hold)
        if self.held and d.reason.startswith("self-echo"):
            self.held = False                 # the "voice" that held me was my own echo: play on
            d.resume = True
            return d
        if self.held:
            d.hold = True
            return d
        if self.critical or not (self.mouth_speaking or self.mouth_seen) or self.speaker == "self":
            return d
        if d.reason.startswith("self-echo") or not self._loud_enough():
            return d
        txt = self.eff_text
        absorbed = self.echo_voiced_ms if c.self_echo_max_ms <= 0 else min(self.echo_voiced_ms, c.self_echo_max_ms)
        vms = max(0.0, self.voiced_ms - absorbed)
        rule = None
        cue = hold_cue(txt) if (c.hold_cues and txt) else None
        if cue:
            rule = f"cue word {cue!r}"
        elif c.hold_ms > 0 and vms >= c.hold_ms and not (txt and is_backchannel(txt)) \
                and not (txt and is_hesitation(txt)):
            rule = f"voice {int(vms)} ms"
        if rule is None:
            return d
        self.held, self.hold_rule, self.hold_vms = True, rule, vms
        self.history.append((self.tier.name, self.tier.name, "hold: " + rule))
        d.hold = True
        d.reason = d.reason + " +hold (" + rule + ")"
        return d

    def _keep_rules(self, d: Decision) -> Decision:
        """Final-decision rewrites: the floor never decides KEEP, and an answer is not an ack."""
        loud = self.loud_seen or self._loud_enough()      # ever over the floor, onset or final
        if d.tier == Tier.BARGE and (self.fizzled or not loud) \
                and not d.reason.startswith("explicit stop"):
            return self._decide(Tier.DEFER, "kept, below the barge floor (" + d.reason + ")",
                                final=True, resume=d.resume)
        if d.tier == Tier.BARGE and self.question and d.reason.startswith("short interjection"):
            # "No." / "Nope." / "It is." over my question: an answer - a turn, not a cut
            return self._decide(Tier.DEFER, "answer to my question (" + d.reason + ")",
                                final=True, resume=d.resume)
        if d.tier == Tier.ACK and self.question and self.text and not is_hesitation(self.text):
            return self._decide(Tier.DEFER, "answer to my question (" + d.reason + ")",
                                final=True, resume=d.resume)
        return d

    def _update(self, obs: Observation) -> Decision:
        if self.mouth_speaking:
            self.mouth_seen = True
        if obs.voiced_ms is not None:
            self.voiced_ms = max(self.voiced_ms, float(obs.voiced_ms))
        if obs.text is not None:
            self.text = obs.text
        if obs.speaker is not None:
            self.speaker = obs.speaker
        if obs.level_dbfs is not None:
            self.level_dbfs = obs.level_dbfs
        if obs.residual_dbfs is not None:
            self.residual_dbfs = obs.residual_dbfs
        if obs.own_words is not None:
            self.own_words = list(obs.own_words)
        c = self.cfg
        final = bool(obs.final or obs.ended)
        was_holding = self.tier in (Tier.DUCK, Tier.PAUSE, Tier.DEFER)

        # 0. mouth idle: overlap logic doesn't apply - the normal listen path owns the turn. Only
        # when the mouth never spoke in this episode: once the watch owns his audio, finishing my
        # line must not close the episode (11-02: his "No." was dropped exactly like that).
        if not self.mouth_speaking and not self.mouth_seen and self.tier == Tier.NONE:
            return self._decide(Tier.NONE, "mouth idle", final=True)
        if not final and self.voiced_ms >= c.onset_ms and self._loud_enough():
            self.loud_seen = True

        # 1. my own voice
        if self.speaker == "self":
            return self._decide(Tier.NONE, "self-voice", final=True, resume=was_holding)

        # self-echo text gate (11-15, borrow #3): my own played words are not his
        raw = self.text
        txt, self.echo_dropped = raw, 0
        if c.self_echo and raw and self.own_words:
            key = (raw, tuple(self.own_words))
            if key != self._echo_key:          # called every 32 ms; text/window change far slower
                self._echo_key, self._echo_val = key, subtract_own_words(raw, self.own_words)
            txt, self.echo_dropped = self._echo_val
            # a long echo of me leaves the odd garbled word unmatched ("virus" for "Iris"): mostly-mine
            # text with at most ONE stray real word is still my echo (a stop phrase or my name never is)
            residue = bool(txt) and self.echo_dropped >= ECHO_RESIDUE_MIN_DROPPED \
                and len(yield_words(txt)) <= 1 and not stop_phrase(txt) and not addressed(txt)
            if norm(raw) and (not txt or residue):
                lone = len(norm(raw).split()) < 2
                if final and (self.speaker == "owner" or lone or self.question):
                    # keep: his voice / a one-word answer / an answer to my question that repeats my
                    # option ("the red one or the blue one?" "the blue one")
                    txt, self.echo_dropped = raw, 0
                elif final and residue:
                    # keep the stray word (Zeke 11-02: never drop his words) but never cut me for it
                    self.echo_voiced_ms = self.voiced_ms
                    return self._decide(Tier.DEFER, "echo residue (1 stray word over my own echo)",
                                        final=True, resume=was_holding)
                elif final or c.self_echo_max_ms <= 0 or self.voiced_ms <= c.self_echo_max_ms:
                    self.echo_voiced_ms = self.voiced_ms   # this much of the "speech" was me
                    if final:
                        return self._decide(Tier.NONE, "self-echo (my own words)", final=True,
                                            resume=was_holding)
                    return self._decide(Tier.NONE, "self-echo so far")
                else:
                    # past the cap: stop trusting "it's all me" - his voice may be masked by my loud echo
                    # (the ASR decodes only the dominant voice), so the duration ladder below runs again
                    self.echo_voiced_ms = float(c.self_echo_max_ms)
                    txt = ""
        self.eff_text = txt
        absorbed = self.echo_voiced_ms if c.self_echo_max_ms <= 0 else min(self.echo_voiced_ms, c.self_echo_max_ms)
        vms = max(0.0, self.voiced_ms - absorbed)   # his speech, my echo's share removed

        stop = stop_phrase(txt) if txt else None
        owner_ok = self.speaker in ("owner", None)   # None = no verdict yet / voice-id off

        # 2. explicit stop wins over everything but self-voice
        if stop and self._loud_enough():
            if owner_ok:
                return self._decide(Tier.BARGE, "explicit stop: " + repr(stop), final=final)
            return self._decide(Tier.PAUSE, "explicit stop from unverified speaker: " + repr(stop),
                                final=final, enqueue=final, fenced=final)

        # 3. not enough evidence yet / ambient. The level gate is ONSET evidence: once the final
        # transcript has real words, Whisper outranks a level average that sagged as he trailed
        # off (10-31: every real interruption on his headset resolved NONE here and I resumed).
        # Echo of my own voice is still caught by the self-voice step above.
        if not self._loud_enough() and not (final and norm(txt)):
            if final:
                return self._decide(Tier.NONE, "below echo residual / floor", final=True, resume=was_holding)
            return self._decide(Tier.NONE, "below echo residual / floor")
        if vms < c.onset_ms and not txt:
            if final:
                return self._decide(Tier.NONE, "too short", final=True, resume=was_holding)
            return self._decide(Tier.NONE, "onset pending")

        # final with nothing intelligible: a cough, a noise - resume
        if final and not norm(txt):
            return self._decide(Tier.NONE, "no words (noise/cough)", final=True, resume=was_holding)

        # 6 (checked before 4/5: an ack never needs deferring). Backchannel - only short ones.
        if txt and is_backchannel(txt) and vms <= c.backchannel_max_ms:
            if final:
                return self._decide(Tier.ACK, "backchannel", final=True, resume=was_holding,
                                    ack_text=self.text)
            # partial says ack - stay ducked (or at NONE) until it ends; never pause for it
            return self._decide(Tier.DUCK if vms >= c.duck_ms else Tier.NONE,
                                "backchannel so far", resume=self.tier > Tier.DUCK)

        # 4. unverified speaker: never steers cognition while I talk
        if self.speaker == "unknown":
            if final or vms >= c.pause_ms:
                return self._decide(Tier.DEFER, "unverified speaker", final=final)
            return self._decide(Tier.DUCK, "unverified speaker, starting")

        # 5. a critical line: duck, then defer
        if self.critical:
            if final or vms >= c.pause_ms:
                return self._decide(Tier.DEFER, "critical line in progress", final=final)
            return self._decide(Tier.DUCK, "critical line, starting")

        nw = real_words(txt) if txt else 0
        # 7. addressed to me with real words
        if txt and addressed(txt) and nw >= 1:
            return self._decide(Tier.BARGE, "addressed to me", final=final)
        # 9. ladder (BARGE first: it outranks the word PAUSE below)
        if nw >= c.barge_words or vms >= c.barge_ms:
            return self._decide(Tier.BARGE, f"taking the floor ({nw} words, {int(vms)} ms)",
                                final=final)
        if final:
            # short but real words (1-2, not a backchannel): a brief interjection - barge so it is
            # answered, unless it is a lone filler word
            if nw >= 1:
                return self._decide(Tier.BARGE, f"short interjection ({nw} words)", final=True)
            return self._decide(Tier.ACK, "filler only", final=True, resume=was_holding, ack_text=self.text)
        # 8. word evidence (11-15, borrow #1): real words he is saying, not my echo, not an ack -
        # stop the mouth now instead of waiting out pause_ms (PersonaPlex yields in 0.24-0.40 s)
        if c.pause_words > 0 and txt:
            nyw = len(yield_words(txt))
            if nyw >= c.pause_words:
                return self._decide(Tier.PAUSE, f"words: {nyw} real words ({int(vms)} ms)")
        if vms >= c.pause_ms:
            return self._decide(Tier.PAUSE, f"speech {int(vms)} ms")
        if vms >= c.duck_ms:
            return self._decide(Tier.DUCK, f"speech {int(vms)} ms")
        return self._decide(Tier.NONE, "onset")
