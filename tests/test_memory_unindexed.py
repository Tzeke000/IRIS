import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "memory_unindexed", Path(__file__).resolve().parents[1] / "scripts/server/memory_unindexed.py")
mu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mu)


def test_adds_only_lost_notes_once(tmp_path):
    (tmp_path / "MEMORY.md").write_text("[known](known.md)\n")
    (tmp_path / "index_archive.md").write_text("# index\n")
    (tmp_path / "known.md").write_text("# Known\n")
    (tmp_path / "lost.md").write_text("---\nname: lost\ndescription: READ FIRST — how the lamp works\n---\n# x\n")
    (tmp_path / "handoff_auto_watchdog_1.md").write_text("log\n")
    for _ in range(2):
        mu.main(["--dir", str(tmp_path)])
    assert (tmp_path / "index_archive.md").read_text() == "# index\n\n- [lost](lost.md) — how the lamp works\n"
