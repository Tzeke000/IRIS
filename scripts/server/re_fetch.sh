#!/usr/bin/env bash
# re_fetch.sh GAME_DIR_ON_TOWER REGEX [MAX_MB] [DEST] — copy SELECTED files of a game off Zeke's tower for study (11-13).
# Why: 11-13 I hand-rolled the stage→zip→scp→unzip→clean dance three times (BONELAB code, B&S DLLs, BONELAB data bundles), and quoting
# paths with '&' through ssh/cmd broke twice. This does it once, safely: files under the game dir whose NAME matches REGEX and are < MAX_MB
# (default 3) are staged on the tower in D:\iris_tmp, zipped, copied to DEST (default /data/re_targets/<game name>/fetch_<date>), unzipped,
# and the tower temp is DELETED. Read-only on the game. Uses remote_ps.sh (no nested quoting).
#   re_fetch.sh 'D:\Games\steamapps\common\BONELAB' 'avatar|rig' 40
#   re_fetch.sh 'D:\Games\steamapps\common\Blade & Sorcery' 'mace|shield|ragdoll|catalog' 20
# LEARN + REWRITE ONLY: what's fetched is for study; never copy their code/assets into a LUMEN repo.
set -uo pipefail
[ $# -ge 2 ] || { sed -n 2,10p "$0"; exit 2; }
SRC=$1; RX=$2; MAXMB=${3:-3}; P=${SRC//\\//}; G=${P#*common/}; NAME=$(echo "${G%%/*}" | tr ' &' '__')   # the game folder under steamapps/common
RUN=re_fetch_$(date +%m%d_%H%M%S)_$$   # (hfleet-1122) per-run: two fetches at once used to share D:\iris_tmp and wipe each other
DEST=${4:-/data/re_targets/${NAME,,}/fetch_$(date +%m%d_%H%M)_$$}
RPS=${RE_FETCH_RPS:-/home/iris/IRIS/scripts/server/remote_ps.sh}   # env seam for tests
ps1=$(mktemp /tmp/re_fetch_XXXX.ps1)
cat > "$ps1" <<PS
\$src = @'
$SRC
'@
\$src = \$src.Trim()
\$rx = @'
$RX
'@
\$rx = \$rx.Trim()
\$run = 'D:\iris_tmp\\$RUN'
\$stage = Join-Path \$run 'files'
if (Test-Path \$run) { Remove-Item -Recurse -Force \$run }
New-Item -ItemType Directory -Force -Path \$stage | Out-Null
\$sel = Get-ChildItem -LiteralPath \$src -Recurse -File | Where-Object { \$_.Name -match \$rx -and \$_.Length -lt ($MAXMB * 1MB) }
foreach (\$f in \$sel) { Copy-Item -LiteralPath \$f.FullName -Destination \$stage }
\$n = (Get-ChildItem \$stage).Count
if (\$n -eq 0) { 'files=0'; exit 3 }
Compress-Archive -Path (Join-Path \$stage '*') -DestinationPath (Join-Path \$run 're_fetch.zip')
"files=\$n zipMB=\$([math]::Round((Get-Item (Join-Path \$run 're_fetch.zip')).Length/1MB,1))"
PS
out=$(timeout 1800 bash "$RPS" tower "$ps1" 2>&1); rc=$?; rm -f "$ps1"; echo "$out" | tail -2
[ $rc = 0 ] || { echo "✗ staging failed (rc $rc)"; exit 1; }
mkdir -p "$DEST" && timeout 1800 scp -q -o BatchMode=yes tower:"D:/iris_tmp/$RUN/re_fetch.zip" "$DEST/" && unzip -q -o "$DEST/re_fetch.zip" -d "$DEST" && rm "$DEST/re_fetch.zip"
echo "Remove-Item -Recurse -Force 'D:\\iris_tmp\\$RUN'; 'tower temp cleaned ($RUN)'" | timeout 60 bash "$RPS" tower - 2>&1 | tail -1
echo "✓ $(ls "$DEST" | wc -l) files → $DEST ($(du -sh "$DEST" | cut -f1))"
