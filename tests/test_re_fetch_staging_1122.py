"""hfleet-1122: two re_fetch.sh runs at once used to share D:\\iris_tmp on the tower and each run WIPED it (the other
run's staged files + zip gone). Each run now stages in its own D:\\iris_tmp\\re_fetch_<stamp>_<pid> and removes only that."""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RF = ROOT / "scripts" / "server" / "re_fetch.sh"


def test_each_run_stages_in_its_own_dir(tmp_path):
    cap = tmp_path / "cap"
    cap.mkdir()
    stub = tmp_path / "rps.sh"   # stands in for remote_ps.sh: keep the staging script, report "files=0"
    stub.write_text(f'#!/bin/bash\ncp "$2" "{cap}/$(date +%s%N).ps1"; echo files=0; exit 3\n')
    env = dict(os.environ, RE_FETCH_RPS=str(stub))
    for _ in range(2):
        r = subprocess.run(["bash", str(RF), r"D:\Games\steamapps\common\BONELAB", "rig", "3", str(tmp_path / "d")],
                           env=env, capture_output=True, text=True, timeout=30)
        assert "staging failed" in r.stdout
    scripts = [p.read_text() for p in sorted(cap.glob("*.ps1"))]
    runs = [re.search(r"\$run = '(D:\\iris_tmp\\re_fetch_[0-9_]+)'", s).group(1) for s in scripts]
    assert len(set(runs)) == 2, runs
    for s in scripts:
        assert "Remove-Item -Recurse -Force 'D:\\iris_tmp'" not in s     # never the shared root
