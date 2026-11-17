#!/bin/bash
# tower_open_url.sh URL — open URL in Zeke's DESKTOP browser on the tower (his interactive logon session).
# Why (11-16): `remote_ps.sh tower` + Start-Process runs in a hidden non-interactive session — he saw NOTHING.
# Works: write a .url shortcut in %TEMP%, then a one-shot schtasks /IT task runs explorer.exe on it in his session
# (same pattern as scripts/git_push_desktop.ps1). Only when Zeke ASKED for it (never steal focus from his game).
set -euo pipefail
URL="${1:?usage: tower_open_url.sh URL}"
case "$URL" in https://*|http://*) ;; *) echo "refuse: not an http(s) URL" >&2; exit 2;; esac
D="$(cd "$(dirname "$0")" && pwd)"
T=$(mktemp /tmp/tower_open_XXXX.ps1)
cat > "$T" <<PS
\$u = '$URL'
\$f = Join-Path \$env:TEMP 'iris_open.url'
Set-Content -Path \$f -Value ("[InternetShortcut]\`r\`nURL=" + \$u) -Encoding ASCII
\$task = 'IrisOpenUrl'
schtasks /create /tn \$task /tr ("explorer.exe " + \$f) /sc once /st 23:59 /it /f | Out-Null
schtasks /run /tn \$task | Out-Null
Start-Sleep -Seconds 3
schtasks /delete /tn \$task /f | Out-Null
"opened in Zeke's session: " + \$u.Substring(0, [Math]::Min(60, \$u.Length))
PS
timeout 60 "$D/remote_ps.sh" tower "$T"; rc=$?; rm -f "$T"; exit $rc
