# Creates a desktop shortcut pointing to LocaTrans.exe (native GUI launcher with LT icon).
$root = Split-Path -Parent $PSScriptRoot
$exePath = Join-Path $root 'LocaTrans.exe'
$wsh = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'LocaTrans.lnk'

$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath = $exePath
$sc.WorkingDirectory = $root
$sc.IconLocation = "$exePath,0"
$sc.Description = 'LocaTrans offline translator'
$sc.Save()
