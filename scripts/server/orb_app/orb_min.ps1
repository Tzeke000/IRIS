# orb_min.ps1 — minimize the orb app window (Zeke 12-19: roommate in; keep the console open). Runs in his session.
Add-Type @"
using System; using System.Text; using System.Runtime.InteropServices;
public class M {
 public delegate bool EP(IntPtr h, IntPtr l);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EP f, IntPtr l);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
}
"@
$log = "D:\Wren-Companion\.tmp\orbcpu\orb_min.log"
$pids = @(Get-Process iris-control* -EA 0 | % Id)
$n = 0
[M]::EnumWindows({ param($h,$l) $p=0; [void][M]::GetWindowThreadProcessId($h,[ref]$p); if(($pids -contains $p) -and [M]::IsWindowVisible($h)){ [void][M]::ShowWindow($h,6); $script:n++ }; $true }, [IntPtr]::Zero) | Out-Null
"$(Get-Date -f s) pids=$($pids -join ',') minimized=$n" | Add-Content $log
