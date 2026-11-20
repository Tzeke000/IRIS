#!/usr/bin/env python3
"""Guard (2026-11-20): a shell COMMENT can never sit inside a '\\'-continued command.

backup_to_tower.sh had `ssh … 'tar -cf - …'   # note \\` — the '\\' sits INSIDE the comment, so it does not continue the line.
The command ended there, ssh's tar stream (the temple server key + every invite) went to STDOUT = the journal, nightly for
13 nights, and the real redirect on the next line made an empty file ⇒ the backup silently lacked those secrets.
`bash -n` accepts it (it IS valid bash), so this needs its own check.

A hit = a line whose previous line ends with '\\' (so it is a continuation) AND which itself carries a trailing comment
ending in '\\' — the author meant to continue but the comment swallowed it.

  python3 scripts/precommit_shell_continuation.py [FILES…]   (no args = every tracked *.sh; exit 1 on a hit)
"""
import re
import subprocess
import sys

PAT = re.compile(r"""(^|\s)#[^'"]*\\\s*$""")


def scan(path: str) -> list:
    try:
        lines = open(path, errors="replace").read().split("\n")
    except OSError:
        return []
    hits = []
    for i, line in enumerate(lines):
        if i > 0 and lines[i - 1].rstrip().endswith("\\") and PAT.search(line) and not line.lstrip().startswith("#"):
            hits.append("%s:%d: a comment ends in '\\' inside a continued command — the '\\' is commented out, the "
                        "command ENDS here (move the comment above the command)" % (path, i + 1))
    return hits


def main(argv: list) -> int:
    files = argv or subprocess.run(["git", "ls-files", "*.sh"], capture_output=True, text=True).stdout.split()
    hits = [h for f in files if f.endswith(".sh") for h in scan(f)]
    for h in hits:
        print(h)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
