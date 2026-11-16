"""11-15 voicefix: the early resumable HOLD (Zeke + Vale plan) - pause my audio on acoustic evidence or a
correction cue, decide the turn on the words. Synthetic frames (32 ms each) + scripted partials, through the
REAL classifier and watch. The five checks of the plan:
  1. "yeah" / "mm-hmm" during a long answer -> I keep going (no hold for a short ack; resume if one held)
  2. "wait, that's wrong" in my first sentence -> audio held before he has finished
  3. "yeah, but that was yesterday" -> a real turn (barge), not an ack
  4. a mid-thought pause -> handled by the end-of-turn rules (tests/test_voicefix_eot.py)
  5. my own echo while I talk -> no hold that sticks (self-echo releases it)
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "voice"))
import iris_duplex_watch as W  # noqa: E402
import iris_interrupt_tiers as T  # noqa: E402
from iris_interrupt_tiers import Observation, Tier, TierConfig  # noqa: E402

LOUD = np.full(512, 0.05, np.float32)      # -26 dBFS (his headset voice is -37..-46; floor -50 live)
QUIET = np.zeros(512, np.float32)
LIVE = {"tier_pause_ms": 1100, "tier_min_rms_dbfs": -50.0, "tier_duck_db": 0.0}


class Mouth:
    def __init__(self, can_hold=True):
        self.log = []
        self.can_hold = can_hold

    def actions(self):
        return W.MouthActions(
            duck=lambda g: self.log.append(("duck", g)), unduck=lambda: self.log.append(("unduck",)),
            pause=lambda: self.log.append(("cut",)), resume=lambda: self.log.append(("respeak",)),
            hold=lambda: (self.log.append(("hold",)) or True) if self.can_hold else False,
            unhold=lambda: self.log.append(("unhold",)))


def run(voiced_chunks, partials, *, ctl=None, final=None, own=None, tail=25, mouth=None, speaker="owner"):
    """voiced_chunks: how many 32 ms voiced chunks he speaks (then `tail` silent ones).
    partials: {chunk_index_from_his_first_voiced_chunk: text} - what the streaming ASR shows from then on.
    Hold/cut chunk indices are counted from his first voiced chunk too (x 32 ms = from speech onset).
    Returns (decision, clf, actions, first_hold_chunk, first_cut_chunk)."""
    cfg = TierConfig.from_control(dict(LIVE, **(ctl or {})))
    m = mouth or Mouth()
    acts = m.actions()
    if not W.hold_enabled(cfg):
        acts = W.MouthActions(pause=lambda: m.log.append(("cut",)), resume=lambda: m.log.append(("respeak",)))
    k = {"i": -1, "onset": None, "hold": None, "cut": None}
    spec = [(LOUD, 0.95)] * voiced_chunks + [(QUIET, 0.0)] * tail

    def it():
        for j, fp in enumerate(spec):
            k["i"] = j
            if acts.state == "held" and k["hold"] is None:
                k["hold"] = j
            if acts.first_pause_ts is not None and k["cut"] is None:
                k["cut"] = j
            yield fp

    def text_fn():
        rel = k["i"]
        cur = None
        for at in sorted(partials):
            if rel >= at:
                cur = partials[at]
        return cur

    audio, clf = W.tiered_accumulate(it(), lambda: True, acts, cfg=cfg, threshold=0.5, preroll_chunks=31,
                                     end_silence_chunks=19, max_chunks=10_000, text_fn=text_fn,
                                     own_fn=(lambda c: own) if own is not None else None)
    assert clf is not None
    if acts.state == "held" and k["hold"] is None:
        k["hold"] = k["i"]
    d = clf.update(Observation(text=final if final is not None else (partials[max(partials)] if partials else ""),
                               final=True, speaker=speaker, own_words=own))
    acts.settle(d)
    return d, clf, acts, m, k


def ms(chunks):
    return None if chunks is None else chunks * 32


# ---------------------------------------------------------------- 1. backchannels: keep going
def test_short_yeah_never_holds_and_is_an_ack():
    # "yeah": ~290 ms voiced (the logged 11-02 ack), partial "Yeah" after ~0.5 s
    d, clf, acts, m, k = run(9, {15: "Yeah"})
    assert d.tier == Tier.ACK
    assert not clf.held and ("hold",) not in m.log and ("cut",) not in m.log


def test_mm_hmm_whose_partial_lands_first_never_holds():
    # a long "mm-hmm" (640 ms), but the ASR shows "Mm-hmm" at 400 ms: an ack so far -> no hold
    d, clf, acts, m, k = run(20, {12: "Mm-hmm"})
    assert d.tier == Tier.ACK and not clf.held


def test_long_ack_that_held_resumes_from_the_cursor_not_by_respeaking():
    # 700 ms of "mmmm-hmm" and the ASR shows nothing until the final: the acoustic rule holds at 500 ms,
    # the final says ack -> UNHOLD (continue mid-word), never /stop + re-speak the sentence
    d, clf, acts, m, k = run(22, {}, final="Mm-hmm.")
    assert d.tier == Tier.ACK and clf.held
    assert m.log.count(("hold",)) >= 1 and ("unhold",) in m.log
    assert ("cut",) not in m.log and ("respeak",) not in m.log
    assert acts.state == "normal"


# ---------------------------------------------------------------- 2. "wait, that's wrong"
def test_wait_thats_wrong_holds_before_he_finishes():
    # "wait, that's wrong" ~1.0 s voiced; the stream shows "Wait" at 0.45 s, "Wait, that's" 0.75 s
    d, clf, acts, m, k = run(31, {14: "Wait", 23: "Wait, that's", 30: "Wait, that's wrong"})
    assert d.tier == Tier.BARGE and d.interrupt_turn
    assert k["hold"] is not None or k["cut"] is not None
    first = min(x for x in (k["hold"], k["cut"]) if x is not None)
    assert first < 31, "audio must stop before he finishes the sentence"
    assert ms(first) <= 500


def test_correction_without_a_stop_word_holds_on_voice_alone():
    # "that's not right though" with a SLOW stream: no partial for 1.2 s - the voice rule holds at 500 ms
    d, clf, acts, m, k = run(40, {38: "That's not right though"})
    assert clf.held and clf.hold_rule.startswith("voice")
    assert ms(k["hold"]) <= 620               # tier_hold_ms 600
    assert d.tier == Tier.BARGE and ("cut",) in m.log


def test_cue_word_holds_at_once():
    d, clf, acts, m, k = run(30, {6: "No", 20: "No that was"}, final="No, that was Tuesday.")
    assert clf.hold_rule == "cue word 'no'"
    assert ms(k["hold"]) <= 7 * 32 + 32


# ---------------------------------------------------------------- 3. "yeah, but that was yesterday"
def test_yeah_but_is_a_turn_and_but_holds():
    d, clf, acts, m, k = run(45, {10: "Yeah", 16: "Yeah, but", 28: "Yeah, but that was", 40: "Yeah, but that was yesterday"})
    assert d.tier == Tier.BARGE and d.interrupt_turn
    assert clf.held and clf.hold_rule in ("cue word 'but'", "voice 512 ms")
    assert ms(k["hold"]) <= 17 * 32 + 32


# ---------------------------------------------------------------- 5. my own echo
def test_my_echo_holds_then_releases():
    own = "the lighthouse on the north shore was built in eighteen twelve".split()
    d, clf, acts, m, k = run(25, {17: "the lighthouse on the north"}, final="the lighthouse on the north shore",
                             own=own, speaker=None)
    assert d.tier == Tier.NONE and d.reason.startswith("self-echo")
    assert acts.state == "normal" and ("cut",) not in m.log
    if clf.held or ("hold",) in m.log:
        assert ("unhold",) in m.log


# ---------------------------------------------------------------- safety + fallbacks
def test_old_mouth_without_hold_falls_back_to_the_old_ladder():
    m = Mouth(can_hold=False)
    d, clf, acts, m, k = run(40, {38: "That's not right though"}, mouth=m)
    assert ("hold",) not in m.log and not acts.hold_ok
    assert d.tier == Tier.BARGE and ("cut",) in m.log


def test_kill_switches():
    d, clf, acts, m, k = run(40, {6: "No", 38: "No that's not right"}, ctl={"tier_hold_ms": 0, "tier_hold_cues": 0})
    assert not clf.held and ("hold",) not in m.log
    os.environ["IRIS_EARLY_HOLD"] = "0"
    try:
        c = TierConfig.from_control({})
        assert c.hold_ms == 0 and c.hold_cues == 0
    finally:
        del os.environ["IRIS_EARLY_HOLD"]


def test_critical_line_never_holds():
    cfg = TierConfig.from_control(LIVE)
    clf = T.OverlapClassifier(cfg=cfg, critical=True)
    d = clf.update(Observation(voiced_ms=900, level_dbfs=-30, text="no wait"))
    assert not d.hold


def test_provisional_pause_holds_and_final_barge_cuts():
    # the words rule (2 real words) while held: still a hold (resumable), cut only at the BARGE
    acts = Mouth().actions()
    acts.apply(T.Decision(tier=Tier.PAUSE, reason="words", provisional=True))
    assert acts.state == "held"
    acts.settle(T.Decision(tier=Tier.BARGE, reason="floor", provisional=False))
    assert acts.state == "paused" and acts.calls[-1] == "pause"


def test_hold_refreshes_while_held():
    calls = []
    acts = W.MouthActions(hold=lambda: calls.append(1) or True, unhold=lambda: None)
    W.DUCK_REFRESH_S, old = 0.0, W.DUCK_REFRESH_S
    try:
        for _ in range(3):
            acts.apply(T.Decision(tier=Tier.DUCK, reason="x", hold=True))
    finally:
        W.DUCK_REFRESH_S = old
    assert len(calls) == 3 and acts.calls.count("hold") == 1


def test_hold_cue_helper():
    assert T.hold_cue("Yeah, but that was") == "but"
    assert T.hold_cue("Yeah yeah") is None
    assert T.hold_cue("that isn't it") == "isn't"


def test_held_ack_is_released_as_soon_as_he_goes_quiet():
    # "oh, nice" 700 ms: held at 500 ms of voice, the partial reads "Oh, nice" by 0.6 s; ~256 ms after he
    # stops I carry on - not after end-silence (608 ms) + the final
    d, clf, acts, m, k = run(22, {19: "Oh, nice"}, final="Oh, nice.")
    assert d.tier == Tier.ACK and getattr(clf, "early_releases", 0) == 1
    i_unhold = m.log.index(("unhold",))
    assert ("hold",) in m.log[:i_unhold] and ("cut",) not in m.log


def test_yeah_then_but_holds_again_after_an_early_release():
    # a drawn-out "Yeah." (670 ms) - quiet 350 ms - "but that was yesterday": held, released on the quiet, held again
    # on "but", and the final is his turn
    m = Mouth()
    acts = m.actions()
    cfg = TierConfig.from_control(LIVE)
    spec = [(LOUD, 0.95)] * 21 + [(QUIET, 0.0)] * 11 + [(LOUD, 0.95)] * 30 + [(QUIET, 0.0)] * 25
    k = {"i": -1}
    parts = {21: "Yeah", 36: "Yeah, but", 50: "Yeah, but that was yesterday"}   # "Yeah" lands after the hold

    def it():
        for j, fp in enumerate(spec):
            k["i"] = j
            yield fp

    def text_fn():
        cur = None
        for at in sorted(parts):
            if k["i"] >= at:
                cur = parts[at]
        return cur
    audio, clf = W.tiered_accumulate(it(), lambda: True, acts, cfg=cfg, threshold=0.5, preroll_chunks=31,
                                     end_silence_chunks=19, max_chunks=10_000, text_fn=text_fn)
    d = clf.update(Observation(text="Yeah, but that was yesterday.", final=True, speaker="owner"))
    acts.settle(d)
    assert d.tier == Tier.BARGE
    assert m.log.count(("hold",)) == 2 and m.log.count(("unhold",)) == 1 and m.log[-1] == ("cut",)
