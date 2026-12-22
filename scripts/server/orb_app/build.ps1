# build.ps1 — build the orb app on the tower WITHOUT touching the running one (Windows allows renaming a live exe).
# Run: tower_job.sh run orbbuild --ram 6 --vram 0 --timeout 1500 -- bash remote_ps.sh tower build.ps1 ; then swap.ps1.
# On failure the old exe is put back under its own name. Nothing is written to C:.
$app="D:\Wren-Companion\apps\ava-control"; $rel="$app\src-tauri\target\release"
$env:TEMP="D:\Wren-Companion\.tmp"; $env:TMP=$env:TEMP
$exe="$rel\iris-control.exe"; $prev="$rel\iris-control.prev.exe"
if (Test-Path $exe) {
  if (Test-Path $prev) { Move-Item $prev ("$rel\iris-control.prev{0:MMdd_HHmm}.exe" -f (Get-Item $prev).LastWriteTime) -Force }
  Move-Item $exe $prev -Force
}
Set-Location $app
cmd /c "npx tauri build --no-bundle 2>&1" | Select-Object -Last 25
if (-not (Test-Path $exe)) { Move-Item $prev $exe -Force; "BUILD FAILED - old exe restored"; exit 1 }
Get-Item $exe | Select-Object Name,Length,LastWriteTime | Format-List
"BUILD OK"
