# One-time setup on a Windows PC: Photo Sorter starts with Windows, the CMS "Start Photo Sorter"
# button works (photosorter:// link), and the CMS you name is allowed to use it. Safe to run again.
param([string]$Origin = "")
$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $dir "venv\Scripts\pythonw.exe"
$launch = Join-Path $dir "launch.pyw"
if (-not (Test-Path $py)) { Write-Host "Run start.bat once first (it installs what Photo Sorter needs), then run this again."; exit 1 }

# 1. photosorter:// link (the CMS button). Per-user, no administrator rights needed.
$k = "HKCU:\Software\Classes\photosorter"
New-Item -Path $k -Force | Out-Null
Set-Item -Path $k -Value "URL:Photo Sorter"
New-ItemProperty -Path $k -Name "URL Protocol" -Value "" -Force | Out-Null
New-Item -Path "$k\shell\open\command" -Force | Out-Null
Set-Item -Path "$k\shell\open\command" -Value ('"{0}" "{1}" "%1"' -f $py, $launch)

# 2. Start with Windows (a shortcut in this user's Startup folder)
$tmp = Join-Path $env:TEMP "Photo Sorter startup.lnk"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($tmp)
$s.TargetPath = $py; $s.Arguments = ('"{0}"' -f $launch); $s.WorkingDirectory = $dir
$s.Description = "Start Photo Sorter in the background"; $s.Save()
Copy-Item -LiteralPath $tmp -Destination (Join-Path ([Environment]::GetFolderPath("Startup")) "Photo Sorter.lnk") -Force
Remove-Item -LiteralPath $tmp -Force

# 3. The CMS that may use it (only a plain address like https://cms.example.com)
if ($Origin -match '^https?://[A-Za-z0-9.-]+(:\d+)?$') {
  New-Item -ItemType Directory -Force (Join-Path $dir "data") | Out-Null
  Set-Content -Path (Join-Path $dir "data\cms_origin.txt") -Value $Origin -Encoding ascii
  Write-Host "Allowed CMS: $Origin"
}

# 4. Desktop shortcut + start it now
& (Join-Path $dir "create-shortcut.ps1")
Start-Process -FilePath $py -ArgumentList ('"{0}"' -f $launch)
Write-Host "Photo Sorter is set up. It now starts with Windows, and the CMS can start it with one button."
