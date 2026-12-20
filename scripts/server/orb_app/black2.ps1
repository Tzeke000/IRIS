# black2.ps1 — black out Zeke's SECOND monitor (Zeke 12-19: roommate sleeping, hide the bright wallpaper). Click or Esc closes it.
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$s = [System.Windows.Forms.Screen]::AllScreens | Where-Object { -not $_.Primary } | Select-Object -First 1
if (-not $s) { "no second screen" | Add-Content D:\Wren-Companion\.tmp\orbcpu\black2.log; exit }
$f = New-Object System.Windows.Forms.Form
$f.Text = "IrisBlackScreen"; $f.FormBorderStyle = 'None'; $f.BackColor = [System.Drawing.Color]::Black
$f.StartPosition = 'Manual'; $f.Bounds = $s.Bounds; $f.TopMost = $true; $f.ShowInTaskbar = $false
[System.Windows.Forms.Cursor]::Hide()
$f.Add_KeyDown({ if ($_.KeyCode -eq 'Escape') { $f.Close() } }); $f.Add_MouseClick({ $f.Close() })
"$(Get-Date -f s) black on $($s.DeviceName) $($s.Bounds)" | Add-Content D:\Wren-Companion\.tmp\orbcpu\black2.log
[System.Windows.Forms.Application]::Run($f)
