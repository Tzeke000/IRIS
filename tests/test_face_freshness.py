"""(12-03) A parked camera stops writing _face_results; the inner monologue must not keep reporting the last face as present."""
import time
import brain.iris_inner_monologue as im


def _face_present(g):
    # mirror the gate in iris_inner_monologue (kept in one expression there)
    return bool(g.get("_face_results")) and time.time() - float(g.get("_face_results_ts") or 0.0) < 30.0


def test_stale_face_is_not_present():
    assert not _face_present({"_face_results": [{"person_id": "zeke"}], "_face_results_ts": time.time() - 3600})


def test_unstamped_face_is_not_present():
    assert not _face_present({"_face_results": [{"person_id": "zeke"}]})


def test_fresh_face_is_present():
    assert _face_present({"_face_results": [{"person_id": "zeke"}], "_face_results_ts": time.time()})


def test_gate_matches_source():
    src = open(im.__file__).read()
    assert 'time.time() - float(g.get("_face_results_ts") or 0.0) < 30.0' in src
