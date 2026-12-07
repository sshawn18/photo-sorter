# Creates a "Photo Sorter" shortcut on the Desktop that starts the app.
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$tmp = Join-Path $env:TEMP 'Photo Sorter.lnk'   # built in an ASCII path, then copied (works with non-English Desktop folders)
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($tmp)
$s.TargetPath = Join-Path $dir 'start.bat'
$s.WorkingDirectory = $dir
$s.IconLocation = "$env:SystemRoot\System32\imageres.dll,67"
$s.Description = 'Start Photo Sorter'
$s.Save()
$desk = [Environment]::GetFolderPath('Desktop')
Copy-Item -LiteralPath $tmp -Destination (Join-Path $desk 'Photo Sorter.lnk') -Force
Remove-Item -LiteralPath $tmp -Force
Write-Host "Done. Double-click 'Photo Sorter' on your Desktop to start the app."
