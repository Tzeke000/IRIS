#!/usr/bin/env bash
# ctl_token.sh (9HF3-3, LUMEN code review 11-29 Bug 3) — my VR body's control-socket token, idempotent; never prints it.
# Source of truth: ~/.config/iris/vr_ctl_token (0600, mine — vr_temple_tool, vr_hear, verify.sh, harness vr.sh safe read it).
# Copied root-only to /etc/irisvr/ctl_token = the unit's LoadCredential (the body reads it via --ctl-token-file).
#   ./ctl_token.sh [--dry-run]      token files + install the tracked unit (backup .pre-<stamp>) + daemon-reload
#   ./ctl_token.sh --files-only     just the token files (apply.sh step 3)
# The running body picks it up at its next start (sudo systemctl restart iris-vr-presence) — needs a LUMEN bot build with
# scripts/ctl_token.gd (hf3sec-1130); an older body ignores --ctl-token-file and answers the token line "bad json" (harmless).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; U=iris-vr-presence.service; DRY=0; FILES=0
for a in "$@"; do case $a in --dry-run) DRY=1;; --files-only) FILES=1;; *) echo "unknown arg $a"; exit 2;; esac; done
run() { if [ $DRY = 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }
T=$HOME/.config/iris/vr_ctl_token
if [ ! -s "$T" ]; then
  if [ $DRY = 1 ]; then echo "[dry-run] new token → $T (0600)"
  else mkdir -p "$(dirname "$T")"; (umask 077; head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$T"); fi
fi
run sudo install -d -o root -g root -m 0700 /etc/irisvr
run sudo install -o root -g root -m 0600 "$T" /etc/irisvr/ctl_token
[ $FILES = 1 ] && exit 0
[ -f /etc/systemd/system/$U ] && run sudo cp -p /etc/systemd/system/$U /etc/systemd/system/$U.pre-$(date +%Y%m%d%H%M)
run sudo install -o root -g root -m 0644 "$HERE/$U" /etc/systemd/system/$U
run sudo systemctl daemon-reload
echo "ctl token in place; restart the body to use it: sudo systemctl restart $U"
