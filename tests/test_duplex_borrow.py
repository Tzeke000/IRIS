"""Duplex borrows #1 (yield on word evidence) and #3 (self-echo text gate), 2026-11-15.
voice/iris_interrupt_tiers.py - pure, no audio. Study: profiles/iris/duplex_study_2026-11-15.md §4."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "voice"))

import pytest  # noqa: E402

from iris_interrupt_tiers import (Observation as O, OverlapClassifier, Tier, TierConfig,  # noqa: E402
                                  own_echo_mask, own_words_window, subtract_own_words, yield_words)

CFG = TierConfig(pause_ms=1100)     # the live voice_control value


def clf(**kw):
    return OverlapClassifier(cfg=kw.pop("cfg", TierConfig(pause_ms=1100)), **kw)


# ------------------------------------------------------------------ yield_words

@pytest.mark.parametrize("t,n", [
    ("yeah yeah", 0), ("mm-hm okay", 0), ("um er", 0), ("uh um yeah", 0), ("no wait I meant", 4),
    ("yeah but", 1), ("yeah but the", 2), ("Okay, so", 1), ("", 0), ("hmm, right.", 0),
])
def test_yield_words_counts(t, n):
    assert len(yield_words(t)) == n


# ------------------------------------------------------------------ #1 word-evidence yield

def test_two_real_words_pause_at_600ms():
    c = clf()
    c.update(O(voiced_ms=300))
    d = c.update(O(voiced_ms=600, text="not that"))
    assert d.tier == Tier.PAUSE and d.provisional
    assert d.reason.startswith("words: 2")
    assert c.yield_rule.startswith("words") and c.yield_words_n == 2


def test_no_wait_i_meant_stops_at_600ms():
    d = clf().update(O(voiced_ms=600, text="no wait I meant"))
    assert d.tier in (Tier.PAUSE, Tier.BARGE)      # stop phrase -> BARGE; either way the mouth stops


def test_one_word_does_not_pause_early():
    d = clf().update(O(voiced_ms=600, text="actually"))
    assert d.tier == Tier.DUCK


def test_backchannel_pair_is_ack_not_pause():
    c = clf()
    assert c.update(O(voiced_ms=500, text="yeah yeah")).tier in (Tier.DUCK, Tier.NONE)
    d = c.update(O(voiced_ms=600, text="yeah yeah", final=True))
    assert d.tier == Tier.ACK and c.yield_rule is None      # never stopped the mouth (resume = unduck)


def test_hesitations_never_count():
    d = clf().update(O(voiced_ms=700, text="um er uh"))
    assert d.tier < Tier.PAUSE


def test_backchannel_led_real_words_pause():
    d = clf().update(O(voiced_ms=600, text="yeah but the"))
    assert d.tier == Tier.PAUSE


def test_three_words_still_barge():
    d = clf().update(O(voiced_ms=600, text="that is wrong"))
    assert d.tier == Tier.BARGE


def test_duration_fallback_without_words():
    c = clf()
    assert c.update(O(voiced_ms=1000)).tier == Tier.DUCK
    d = c.update(O(voiced_ms=1150))
    assert d.tier == Tier.PAUSE and c.yield_rule.startswith("speech")


def test_pause_words_zero_turns_it_off():
    c = clf(cfg=TierConfig(pause_ms=1100, pause_words=0))
    assert c.update(O(voiced_ms=600, text="not that")).tier == Tier.DUCK


def test_env_kill_switch(monkeypatch):
    monkeypatch.setenv("IRIS_YIELD_ON_WORDS", "0")
    assert TierConfig.from_control({"tier_pause_words": 2}).pause_words == 0
    monkeypatch.delenv("IRIS_YIELD_ON_WORDS")
    assert TierConfig.from_control({"tier_pause_words": 3}).pause_words == 3
    assert TierConfig.from_control({}).pause_words == 2


def test_word_pause_respects_level_floor():
    c = clf()
    d = c.update(O(voiced_ms=600, text="not that", level_dbfs=-60.0))
    assert d.tier == Tier.NONE


def test_word_pause_respects_unverified_speaker():
    d = clf().update(O(voiced_ms=600, text="not that", speaker="unknown"))
    assert d.tier == Tier.DUCK


def test_word_pause_respects_critical_line():
    d = clf(critical=True).update(O(voiced_ms=600, text="not that"))
    assert d.tier == Tier.DUCK


def test_word_pause_then_final_resolves_barge():
    c = clf()
    c.update(O(voiced_ms=600, text="not that"))
    d = c.update(O(voiced_ms=900, text="not that one", final=True, speaker="owner"))
    assert d.tier == Tier.BARGE and d.interrupt_turn


def test_word_pause_then_final_backchannel_resumes():
    """A partial misheard as two words, final says 'mm-hm' -> resume (a false yield, counted)."""
    c = clf()
    assert c.update(O(voiced_ms=600, text="I'm in")).tier == Tier.PAUSE
    d = c.update(O(voiced_ms=700, text="mm-hm", final=True))
    assert d.tier == Tier.ACK and d.resume


# ------------------------------------------------------------------ #3 own-word subtraction

MINE = "the lighthouse on the north cliff was built in eighteen twelve and it still works"


def test_full_echo_is_subtracted():
    kept, n = subtract_own_words("the lighthouse on the north cliff", MINE)
    assert kept == "" and n == 6


def test_garbled_echo_is_subtracted():
    kept, _ = subtract_own_words("the light house on north clif was build", MINE)
    # "light house" splits the word; the rest of the run still matches and is dropped
    assert "north" not in kept and "build" not in kept


def test_dropped_words_in_echo():
    kept, _ = subtract_own_words("lighthouse the north was built eighteen", MINE)
    assert kept == ""


def test_partial_overlap_keeps_his_words():
    kept, n = subtract_own_words("north cliff was built no wait that's wrong", MINE)
    assert kept == "no wait that's wrong" and n == 4


def test_common_words_alone_are_not_echo():
    """His own sentence sharing scattered common words with mine keeps them."""
    kept, n = subtract_own_words("is it the one I liked", MINE)
    assert n == 0 and kept == "is it the one i liked"


def test_lone_word_full_match_is_echo():
    assert subtract_own_words("cliff", MINE) == ("", 1)


def test_no_own_words_is_noop():
    assert subtract_own_words("Hello there", []) == ("hello there", 0)
    assert subtract_own_words("", MINE) == ("", 0)


def test_run_edge_word_reattached():
    assert subtract_own_words("the north cliff was hold on", MINE) == ("hold on", 4)


def test_mask_runs_tolerate_one_gap():
    heard = "the north foo cliff was".split()
    own = "the north cliff was built".split()
    assert own_echo_mask(heard, own) == [True, True, False, True, True]


def test_own_words_window_timing():
    chunks = [("one two three four", 10.0, 12.0),      # words at 10.25 10.75 11.25 11.75
              ("five six seven", 12.0, None)]           # still playing: 2.0 w/s here -> 12.25 12.75 13.25
    w = lambda a, b, **k: own_words_window(chunks, a, b, rate_wps=2.0, **k)   # noqa: E731
    assert w(11.6, 12.5, max_delay_s=0.0, ahead_s=0.0) == ["four", "five"]
    assert w(11.6, 12.5, max_delay_s=0.6, ahead_s=0.0) == ["three", "four", "five"]
    assert w(11.6, 12.5, max_delay_s=0.0, ahead_s=0.5) == ["four", "five", "six"]
    assert own_words_window(chunks, 20.0, 21.0) == []
    assert own_words_window([("", 1.0, 2.0), ("x", None, None)], 0, 9) == []


def test_own_words_window_defaults_lean_inclusive():
    """In-flight chunk: the fast default rate + look-ahead cover a quick talker's words."""
    chunks = [("a b c d e f g h", 0.0, None)]
    assert own_words_window(chunks, 0.0, 1.5) == list("abcdefg")  # 3.5 w/s to t=2.0


# ------------------------------------------------------------------ #3 in the classifier

def test_echo_partial_never_pauses():
    """10-31 raw-echo rooms: my own words heard back used to pause me by duration."""
    c = clf()
    own = MINE.split()
    for ms, t in ((300, "the lighthouse"), (700, "the lighthouse on the north"),
                  (1200, "the lighthouse on the north cliff was built")):
        d = c.update(O(voiced_ms=ms, text=t, own_words=own))
        assert d.tier == Tier.NONE, (ms, d)
    d = c.update(O(voiced_ms=1500, text="the lighthouse on the north cliff was built", final=True,
                   own_words=own))
    assert d.tier == Tier.NONE and not d.provisional and "self-echo" in d.reason


def test_echo_then_his_words_pause_on_his_words_only():
    c = clf()
    own = MINE.split()
    c.update(O(voiced_ms=900, text="the north cliff was", own_words=own))
    d = c.update(O(voiced_ms=1300, text="the north cliff was hold on", own_words=own))
    assert d.tier == Tier.BARGE and "explicit stop" in d.reason
    c2 = clf()
    c2.update(O(voiced_ms=900, text="the north cliff was", own_words=own))
    d = c2.update(O(voiced_ms=1300, text="the north cliff was a mistake", own_words=own))
    # 2 real words of his; echo's 900 ms is not counted as his speech -> word PAUSE, not BARGE
    assert d.tier == Tier.PAUSE and d.reason.startswith("words: 2")


def test_echo_without_text_falls_back_to_duration():
    c = clf()
    d = c.update(O(voiced_ms=1200, own_words=MINE.split()))
    assert d.tier == Tier.PAUSE          # no words decoded yet: the old rule still guards


def test_owner_voiceprint_keeps_repeated_words_at_final():
    c = clf()
    c.update(O(voiced_ms=600, text="north cliff", own_words=MINE.split()))
    d = c.update(O(voiced_ms=800, text="north cliff", final=True, speaker="owner", own_words=MINE.split()))
    assert d.tier == Tier.BARGE          # he repeated my words: a real turn


def test_one_word_answer_repeating_my_option_is_kept():
    c = clf(question=True)
    own = "red or blue".split()
    c.update(O(voiced_ms=400, text="blue", own_words=own))
    d = c.update(O(voiced_ms=500, text="blue", final=True, own_words=own))
    assert d.tier in (Tier.BARGE, Tier.DEFER) and d.enqueue


def test_self_echo_switch_off():
    c = clf(cfg=TierConfig(pause_ms=1100, self_echo=0))
    d = c.update(O(voiced_ms=600, text="the north cliff", own_words=MINE.split()))
    assert d.tier == Tier.BARGE          # old behaviour: my echo reads as 3 real words


def test_echo_stop_word_does_not_stop_me():
    """I said 'wait'; the headset bleed carries 'wait for it' back."""
    c = clf()
    own = "and now wait for it the reveal".split()
    d = c.update(O(voiced_ms=500, text="wait for it", own_words=own))
    assert d.tier == Tier.NONE


def test_long_echo_with_one_garbled_word_is_still_echo():
    """10-31 echo rooms: whisper heard 'virus' for my 'Iris' - one stray word must not cut me."""
    own = "iris let me show you around my app and this is the name of the brain".split()
    c = clf()
    d = c.update(O(voiced_ms=1200, text="virus let me show you around my app", own_words=own))
    assert d.tier == Tier.NONE and "self-echo" in d.reason
    d = c.update(O(voiced_ms=2500, text="virus let me show you around my app and this is the name",
                   final=True, own_words=own))
    assert d.tier == Tier.DEFER and not d.interrupt_turn and d.enqueue      # kept, never a cut
    assert "echo residue" in d.reason


def test_stray_stop_word_over_my_echo_still_stops_me():
    own = "let me show you around my app and this is the name".split()
    d = clf().update(O(voiced_ms=900, text="let me show you around stop", own_words=own))
    assert d.tier == Tier.BARGE and "explicit stop" in d.reason


def test_two_real_words_over_my_echo_still_pause():
    own = "let me show you around my app and this is the name".split()
    d = clf().update(O(voiced_ms=900, text="let me show you around wrong file", own_words=own))
    assert d.tier == Tier.PAUSE


def test_echo_absorbs_voiced_time_without_cap():
    own = MINE.split()
    c = clf()
    c.update(O(voiced_ms=3000, text="the lighthouse on the north cliff was built", own_words=own))
    assert c.update(O(voiced_ms=4500, text="the lighthouse on the north cliff was built",
                      own_words=own)).tier == Tier.NONE


def test_echo_cap_lets_a_masked_barge_through():
    """Speakers, no AEC: his voice is masked by my loud echo (ASR hears only me). With a cap, the duration
    ladder counts again past it, so he still stops me."""
    own = MINE.split()
    c = clf(cfg=TierConfig(pause_ms=1100, self_echo_max_ms=1500))
    assert c.update(O(voiced_ms=1400, text="the lighthouse on the north cliff", own_words=own)).tier == Tier.NONE
    # the text is still all mine (his words masked) but 1500 ms cap: vms = 3000 - 1500 -> barge by duration
    d = c.update(O(voiced_ms=1500, own_words=own))
    d = c.update(O(voiced_ms=3000, own_words=own))
    assert d.tier >= Tier.PAUSE


def test_answer_repeating_my_options_is_kept_without_voiceprint():
    own = "do you want the red one or the blue one".split()
    c = clf(question=True)
    assert c.update(O(voiced_ms=500, text="the blue one", own_words=own)).tier == Tier.NONE   # provisional: no cut
    d = c.update(O(voiced_ms=700, text="the blue one", final=True, own_words=own))
    assert d.enqueue and d.tier in (Tier.BARGE, Tier.DEFER)


def test_same_words_without_a_question_are_echo():
    own = "do you want the red one or the blue one".split()
    c = clf()
    c.update(O(voiced_ms=500, text="the blue one", own_words=own))
    d = c.update(O(voiced_ms=700, text="the blue one", final=True, own_words=own))
    assert d.tier == Tier.NONE and "self-echo" in d.reason
