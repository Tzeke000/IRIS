"""Guard (2026-11-20): no tracked shell script hides a '\\' continuation inside a comment.
See scripts/precommit_shell_continuation.py for the incident (backup_to_tower.sh leaked the temple secrets to the journal)."""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(REPO, "scripts"))
import precommit_shell_continuation as g  # noqa: E402


def test_detector_catches_the_backup_bug(tmp_path):
    bad = tmp_path / "bad.sh"
    bad.write_text("if ssh host \\\n     'tar -cf - x'   # a note \\\n     > out.tar; then :; fi\n")
    assert len(g.scan(str(bad))) == 1


def test_detector_ignores_full_comment_lines_and_plain_continuations(tmp_path):
    ok = tmp_path / "ok.sh"
    ok.write_text("# a note \\\nls \\\n  -la   # fine, last line\necho 'a # b \\\\'\n")
    assert g.scan(str(ok)) == []


def test_no_tracked_script_has_it():
    files = subprocess.run(["git", "-C", REPO, "ls-files", "*.sh"], capture_output=True, text=True).stdout.split()
    hits = [h for f in files for h in g.scan(os.path.join(REPO, f))]
    assert hits == [], "\n".join(hits)
