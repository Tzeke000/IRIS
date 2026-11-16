"""11-15 voicefix, plan check 4 ("pause halfway through a thought, then continue: Iris should avoid jumping in
solely because of a short silence"): the lexical end-of-turn judge (voice/iris_eot.py, live with
IRIS_SEMANTIC_EOT=1) must call these mid-thought fragments UNFINISHED so the grace window extends, and must
leave complete sentences alone."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "voice"))
import iris_eot as E  # noqa: E402

MID_THOUGHT = ["So what I want is", "what he said was", "The problem is", "my point was", "Um, so", "Okay so",
               "I was thinking that the", "and then we could", "Yeah, but that was", "we could try it with"]
COMPLETE = ["I know where the store is", "I think so", "I wonder what it is", "Yes it is",
            "I know what the problem is", "No, that was yesterday.", "Wait, that is wrong.", "that is what it is"]


@pytest.mark.parametrize("t", MID_THOUGHT)
def test_mid_thought_fragments_are_unfinished(t):
    v = E.lexical_verdict(t)
    assert v.label == "unfinished", (t, v)
    plan = E.plan_grace(False, v, 1.2)            # even when smart-turn says the audio sounds done
    assert not plan.complete and plan.grace_s > 1.2


@pytest.mark.parametrize("t", COMPLETE)
def test_complete_sentences_are_not_held_open(t):
    assert E.lexical_verdict(t).label != "unfinished", t
