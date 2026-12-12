"""نوافذ اختيار فولدر/ملف الأصلية بتاعة ويندوز (PowerShell + WinForms). على غير ويندوز بترجّع None والواجهة بتسيب كتابة المسار يدوي."""
import subprocess
import sys

_PS = {
    "folder": "Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.Form; $f.TopMost=$true; "
              "$d=New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description='اختار المكان'; "
              "if($d.ShowDialog($f) -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output $d.SelectedPath}",
    "file": "Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.Form; $f.TopMost=$true; "
            "$d=New-Object System.Windows.Forms.OpenFileDialog; $d.Filter='Save Guardian (*.zip)|*.zip|All|*.*'; "
            "if($d.ShowDialog($f) -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output $d.FileName}",
}


def pick(kind):
    if sys.platform != "win32" or kind not in _PS:
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", _PS[kind]], capture_output=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.decode("utf-8", "ignore").strip()
        return out or None
    except Exception:  # noqa
        return None
