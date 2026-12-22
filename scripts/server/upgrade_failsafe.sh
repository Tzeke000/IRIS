#!/usr/bin/env bash
# upgrade_failsafe.sh — watches a model/SDK upgrade restart from OUTSIDE me (own systemd unit) (Zeke 12-21:
# "start a separate process to watch just in case … failsafes … delete them when you're back up").
#   systemd-run --user --unit=iris-upgrade-failsafe --collect /usr/bin/bash /home/iris/IRIS/scripts/server/upgrade_failsafe.sh OLD_MODEL OLD_SDK   # ABSOLUTE path: the unit runs in $HOME
# Waits for ~/.iris_upgrade_ok (I touch it after verifying myself on the new model). Missing after WAIT s ⇒ ROLL BACK:
# pins → OLD_MODEL, claude-agent-sdk → OLD_SDK, supervised restart (.tmp/restart_cc.flag), DM Zeke. Then a second wait;
# still nothing ⇒ DM Zeke "both failed". The marker found ⇒ exits quietly (I stop/delete it).
set -u
ROOT=/home/iris/IRIS; OLD_MODEL=$1; OLD_SDK=$2; WAIT=${WAIT:-1500}; OK=$HOME/.iris_upgrade_ok
PY=/home/iris/venvs/iris-v100/bin/python
log() { echo "$(date '+%F %T') [failsafe] $*" | tee -a "$ROOT/state/upgrade_failsafe.log"; }
dm() { $PY "$ROOT/scripts/discord_dm_user.py" "$($PY -c "import json;print(json.load(open('$ROOT/config/private.local.json'))['zeke_discord_user_id'])")" "$1" >/dev/null 2>&1 || log "DM failed"; }
waitok() { local end=$(( $(date +%s) + WAIT )); while [ "$(date +%s)" -lt "$end" ]; do [ -e "$OK" ] && return 0; sleep 15; done; return 1; }

rm -f "$OK"; log "armed: waiting ${WAIT}s for $OK (rollback → $OLD_MODEL, sdk $OLD_SDK)"
waitok && { log "OK marker seen — upgrade good, exiting"; exit 0; }
log "NO OK marker — rolling back"
cd "$ROOT" && sed -i "s/claude-opus-5-6/$OLD_MODEL/g" scripts/server/{start_iris_linux,start_iris_cli_linux,selfcheck,helper,render_judge,vfx_judge}.sh
/home/iris/venvs/iris-v100/bin/pip install -q "claude-agent-sdk==$OLD_SDK" >>"$ROOT/state/upgrade_failsafe.log" 2>&1
touch "$ROOT/.tmp/restart_cc.flag"
dm "⚠️ Iris failsafe: I didn't come back healthy on Opus 5.6 within $((WAIT/60)) min, so the watcher rolled me back to $OLD_MODEL + the old SDK and restarted me. Give it a few minutes."
waitok && { log "rollback came back OK"; dm "✅ Iris failsafe: the rollback worked, I'm back on $OLD_MODEL."; exit 0; }
log "rollback ALSO failed"; dm "🆘 Iris failsafe: the rollback didn't come back either. I need you: check tmux 'iris' on the server (journalctl --user -u iris-stack)."
