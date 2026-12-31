$ErrorActionPreference = 'SilentlyContinue'

$signature = @'
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class WinEnv {
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr hWnd, int nIndex);
  [DllImport("user32.dll")] public static extern int GetWindowTextLength(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern int GetWindowThreadProcessId(IntPtr hWnd, out int pid);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hWnd, int attr, out int value, int size);

  [StructLayout(LayoutKind.Sequential)]
  public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }

  public static IntPtr Foreground;
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();

  public static List<string> Snapshot(int ownPid) {
    var list = new List<string>();
    Foreground = GetForegroundWindow();
    EnumWindows((hWnd, lParam) => {
      if (!IsWindowVisible(hWnd)) return true;
      if (IsIconic(hWnd)) return true;
      int pid;
      GetWindowThreadProcessId(hWnd, out pid);
      if (pid == ownPid) return true;
      if (GetWindowTextLength(hWnd) <= 0) return true;
      int exStyle = GetWindowLong(hWnd, -20);
      if ((exStyle & 0x00000080) != 0) return true;          // WS_EX_TOOLWINDOW
      if ((exStyle & 0x08000000) != 0) return true;          // WS_EX_NOACTIVATE
      int cloaked = 0;
      DwmGetWindowAttribute(hWnd, 14, out cloaked, sizeof(int));
      if (cloaked != 0) return true;
      RECT rect;
      if (!GetWindowRect(hWnd, out rect)) return true;
      int w = rect.Right - rect.Left;
      int h = rect.Bottom - rect.Top;
      if (w < 160 || h < 80) return true;
      list.Add("R|" + hWnd.ToInt64() + "|" + rect.Left + "|" + rect.Top + "|" + w + "|" + h);
      return true;
    }, IntPtr.Zero);
    return list;
  }
}
'@

Add-Type -TypeDefinition $signature -Language CSharp

[WinEnv]::SetProcessDPIAware() | Out-Null

$ownPid = 0
if ($args.Length -gt 0) { [int]::TryParse($args[0], [ref]$ownPid) | Out-Null }

$stdout = [Console]::Out
while ($true) {
  $lines = [WinEnv]::Snapshot($ownPid)
  foreach ($line in $lines) { $stdout.WriteLine($line) }
  $stdout.WriteLine('E|' + ([WinEnv]::Foreground).ToInt64())
  $stdout.Flush()
  Start-Sleep -Milliseconds 1200
}

