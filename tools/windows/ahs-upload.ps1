<#
.SYNOPSIS
  Copy this PC's AHSnapshot game files to the shared folder. No Python needed.

.DESCRIPTION
  Copies every WTF\Account\<ACCOUNT>\SavedVariables\AHSnapshot.lua under the WoW folder to
  <ShareDir>\raw\<COMPUTERNAME>_<ACCOUNT>.lua when it has changed. The analysis PC's
  `ahs.py import` splits those files into one file per snapshot and imports them.

  -Install registers a scheduled task for the current Windows user that runs this every
  30 minutes without opening a window. No administrator rights are needed. -Uninstall
  removes it. Run either once per Windows user that plays WoW on this PC.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\windows\ahs-upload.ps1 -ShareDir "\\PLEXBOX\storage\wow-ah-tracker" -Install

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\windows\ahs-upload.ps1 -ShareDir "\\PLEXBOX\storage\wow-ah-tracker"
  (copy once, now)
#>
[CmdletBinding()]
param(
  [string]$ShareDir,
  [string[]]$WowDir = @(
    "C:\Program Files (x86)\World of Warcraft",
    "C:\Program Files\World of Warcraft",
    "D:\World of Warcraft",
    "D:\Games\World of Warcraft"
  ),
  [int]$Minutes = 30,
  [switch]$Install,
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "AHSnapshot upload ($env:USERNAME)"

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Output "Removed scheduled task '$TaskName' (if it existed)."
  return
}

if (-not $ShareDir) { throw "Pass -ShareDir, the shared folder, e.g. \\PLEXBOX\storage\wow-ah-tracker" }

function Assert-ShareDir {
  $ok = $false
  try { $ok = Test-Path -LiteralPath $ShareDir -PathType Container } catch { }
  if (-not $ok) {
    throw "Shared folder not reachable: $ShareDir. Check the path, then open it once in File Explorer and sign in with 'Remember my credentials'."
  }
}

function Copy-GameFiles {
  Assert-ShareDir
  $raw = Join-Path $ShareDir "raw"
  New-Item -ItemType Directory -Force -Path $raw | Out-Null
  $found = 0
  foreach ($root in $WowDir) {
    if (-not (Test-Path -LiteralPath $root)) { continue }
    $files = Get-ChildItem -Path (Join-Path $root "*\WTF\Account\*\SavedVariables\AHSnapshot.lua") -ErrorAction SilentlyContinue
    foreach ($src in $files) {
      $found++
      $account = $src.Directory.Parent.Name
      $flavor = $src.Directory.Parent.Parent.Parent.Parent.Name   # _forever_, _classic_era_, ...
      $name = "{0}_{1}.lua" -f $env:COMPUTERNAME, $account
      if ($flavor -ne "_forever_") { $name = "{0}_{1}{2}.lua" -f $env:COMPUTERNAME, $account, $flavor }
      $dest = Join-Path $raw $name
      if (Test-Path -LiteralPath $dest) {
        $d = Get-Item -LiteralPath $dest
        if ($d.Length -eq $src.Length -and $d.LastWriteTimeUtc -eq $src.LastWriteTimeUtc) {
          Write-Output "unchanged  $($src.FullName)"
          continue
        }
      }
      # copy under a temporary name, then rename, so the analysis PC never reads half a file
      $tmp = "$dest.$env:COMPUTERNAME.tmp"
      Copy-Item -LiteralPath $src.FullName -Destination $tmp -Force
      Move-Item -LiteralPath $tmp -Destination $dest -Force
      Write-Output ("copied     {0} -> {1} ({2:N0} KB)" -f $src.FullName, $dest, ($src.Length / 1KB))
    }
  }
  if ($found -eq 0) {
    Write-Output "No AHSnapshot.lua found under: $($WowDir -join ', '). Log out or /reload once in game, or pass -WowDir."
  }
}

if ($Install) {
  Assert-ShareDir   # never save a task that points at a folder this user can't reach
  $script = $MyInvocation.MyCommand.Path
  $wow = ($WowDir | ForEach-Object { "'" + ($_ -replace "'", "''") + "'" }) -join ","
  $command = "& '$($script -replace "'", "''")' -ShareDir '$($ShareDir -replace "'", "''")' -WowDir $wow"
  $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
  $ps = Join-Path $PSHOME "powershell.exe"
  # conhost --headless runs PowerShell with no window at all, so a full-screen game keeps focus
  $action = New-ScheduledTaskAction -Execute "conhost.exe" `
    -Argument "--headless `"$ps`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand $encoded"
  $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew
  $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Copies AHSnapshot.lua to $ShareDir\raw every $Minutes minutes." -Force | Out-Null
  Write-Output "Scheduled task '$TaskName' copies to $ShareDir every $Minutes minutes. Copying once now:"
}

Copy-GameFiles
