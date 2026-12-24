<#
.SYNOPSIS
  Copy this PC's AHSnapshot game files to the shared folder, and keep the addon and this
  script up to date from it. No Python needed.

.DESCRIPTION
  Copies every WTF\Account\<ACCOUNT>\SavedVariables\AHSnapshot.lua under the WoW folder to
  <ShareDir>\raw\<COMPUTERNAME>_<ACCOUNT>.lua when it has changed. The analysis PC's
  `ahs.py import` splits those files into one file per snapshot and imports them.

  If Auctionator is installed, its Auctionator.lua (daily price history, which Auctionator
  keeps for three weeks only) is copied to <ShareDir>\auctionator\<COMPUTERNAME>_<ACCOUNT>_<date>.lua,
  one copy per day, so its history is kept.

  Updates: the analysis PC's `ahs.py push` publishes the addon and this script to
  <ShareDir>\dist with a manifest of SHA-256 hashes. After copying, each run compares them
  with what is installed:
  - Addon files that differ are copied into every Interface\AddOns\AHSnapshot folder
    (or into _forever_\Interface\AddOns if the addon is not installed yet). Safe while the
    game runs: it loads the new files on /reload or restart. Other addons are never touched.
  - If the published script differs from the installed copy (-InstallPath), it replaces it
    for the next run, after checking that it parses. The previous copy is kept as .bak.
  A missing or unreadable manifest, or a file whose hash does not match it, changes nothing.
  -NoUpdate turns updating off.

  Before a new script replaces this one it must pass its own -SelfTest in a child PowerShell:
  -SelfTest loads the script, checks its parameters and exits 0 without copying anything.

  Status: each run writes <ShareDir>\status\<COMPUTERNAME>_<USERNAME>.json (script hash,
  installed addon version and whether it matches dist, files copied, last update, last error,
  PowerShell version). The analysis PC lists them with `ahs.py status`. Failing to write it
  never stops the run.

  -Install copies this script to -InstallPath (default $HOME\ahs-upload.ps1) and registers a
  scheduled task for the current Windows user that keeps it running without a window (-Watch).
  No administrator rights are needed; running it again just refreshes the task.
  -Uninstall removes the task. Run -Install once per Windows user that plays WoW on this PC.

  -Watch sleeps until Windows reports that the game has written its file (on /reload and logout: the
  game never writes it at another time), copies it, tells the analysis PC (the "notify" address in
  the manifest, if there is one), waits for its import and fetches the new prices. It also does a
  full run every -Minutes, for prices and versions published meanwhile. It ends when this script has
  been updated; the task starts it again within 5 minutes. A task set up by an older version is
  changed to this one.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File "\\YOUR-NAS\share\AHSnapshot\dist\ahs-upload.ps1" -ShareDir "\\YOUR-NAS\share\AHSnapshot" -Install

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File $HOME\ahs-upload.ps1 -ShareDir "\\YOUR-NAS\share\AHSnapshot"
  (copy and update once, now)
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
  [string]$InstallPath = (Join-Path $HOME "ahs-upload.ps1"),
  [switch]$NoUpdate,
  [switch]$SelfTest,
  [switch]$Watch,
  [int]$WatchSeconds = 0,          # with -Watch: end after this long; 0 = no limit
  [switch]$Install,
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "AHSnapshot upload ($env:USERNAME)"
$SelfTestSeconds = 60
$NotTold = $false                 # a file was copied, but the analysis PC has not answered yet
$TaskVersion = "sends the game file as soon as it is saved"     # in the task's description: tells a new task from an old one
# what this run did, for the status file
$Run = @{ Found = 0; Copied = 0; Updates = @(); Errors = @(); Manifest = $null }

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Output "Removed scheduled task '$TaskName' (if it existed)."
  return
}

if (-not $ShareDir) { throw "Pass -ShareDir, the shared folder, e.g. \\YOUR-NAS\share\AHSnapshot" }

function Assert-ShareDir {
  $ok = $false
  try { $ok = Test-Path -LiteralPath $ShareDir -PathType Container } catch { }
  if (-not $ok) {
    throw "Shared folder not reachable: $ShareDir. Check the path, then open it once in File Explorer and sign in with 'Remember my credentials'."
  }
}

function Test-SameFile($src, $dest) {
  $d = Get-Item -LiteralPath $dest -ErrorAction SilentlyContinue
  $null -ne $d -and $d.Length -eq $src.Length -and $d.LastWriteTimeUtc -eq $src.LastWriteTimeUtc
}

function Copy-IfChanged($src, $dest) {
  if (Test-SameFile $src $dest) {
    Write-Output "unchanged  $($src.FullName)"
    return
  }
  # copy under a temporary name, then rename, so the analysis PC never reads half a file
  $tmp = "$dest.$env:COMPUTERNAME.$env:USERNAME.tmp"     # two Windows users may copy at the same moment
  try {
    Copy-Item -LiteralPath $src.FullName -Destination $tmp -Force
    Move-Item -LiteralPath $tmp -Destination $dest -Force
  } catch {
    # two signed-in users see the same save: when the other one was faster, there is nothing left to do
    $why = $_
    foreach ($n in 1..10) {
      if (Test-SameFile $src $dest) {
        Write-Output "unchanged  $($src.FullName) (another user of this PC has just sent it)"
        return
      }
      Start-Sleep -Milliseconds 500
    }
    throw $why
  } finally {
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
  }
  $Run.Copied++
  Write-Output ("copied     {0} -> {1} ({2:N0} KB)" -f $src.FullName, $dest, ($src.Length / 1KB))
}

function Copy-GameFiles {
  Assert-ShareDir
  $raw = Join-Path $ShareDir "raw"
  $daily = Join-Path $ShareDir "auctionator"
  New-Item -ItemType Directory -Force -Path $raw, $daily | Out-Null
  $today = Get-Date -Format "yyyy-MM-dd"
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
      Copy-IfChanged $src (Join-Path $raw $name)
      $auc = Join-Path $src.DirectoryName "Auctionator.lua"
      if (Test-Path -LiteralPath $auc) {
        $aucName = "{0}_{1}_{2}.lua" -f $env:COMPUTERNAME, $account, $today
        Copy-IfChanged (Get-Item -LiteralPath $auc) (Join-Path $daily $aucName)
      }
    }
  }
  $Run.Found = $found
  if ($found -eq 0) {
    Write-Output "No AHSnapshot.lua found under: $($WowDir -join ', '). Log out or /reload once in game, or pass -WowDir."
  }
}

# --------------------------------------------------------------------------- updates

function Get-Sha256([string]$Path) {
  (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Join-Relative([string]$Base, [string]$Relative) {
  # manifest paths use '/'; build the local path one part at a time
  $path = $Base
  foreach ($part in $Relative.Split('/')) { $path = Join-Path $path $part }
  $path
}

function Read-Manifest([string]$Dist) {
  # the published manifest; $null if there is none yet; throws if it is unreadable or invalid
  $file = Join-Path $Dist "manifest.json"
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
  try { $m = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { throw "$file is not valid JSON" }
  $safeName = '^[A-Za-z0-9_][A-Za-z0-9_.-]*$'
  $ok = $m -and $m.format -eq 1 -and $m.addon -and $m.uploader -and
    ([string]$m.addon.folder) -match $safeName -and ([string]$m.uploader.path) -match $safeName -and
    ([string]$m.uploader.sha256) -match '^[0-9a-f]{64}$' -and @($m.addon.files).Count -gt 0
  foreach ($f in @($m.addon.files)) {
    $bad = @(([string]$f.path).Split('/') | Where-Object { $_ -notmatch $safeName -or $_ -eq '..' })
    if ($bad.Count -gt 0 -or -not ([string]$f.sha256 -match '^[0-9a-f]{64}$')) { $ok = $false }
  }
  if (-not $ok) { throw "$file is not a valid manifest" }
  $m
}

function Get-AddonDirs([string]$Folder) {
  # every installed copy of the addon; if there is none, the Forever client's AddOns folder
  $dirs = @()
  foreach ($root in $WowDir) {
    if (-not (Test-Path -LiteralPath $root)) { continue }
    $dirs += @(Get-ChildItem -Path (Join-Path $root "*\Interface\AddOns\$Folder") -Directory -ErrorAction SilentlyContinue |
      ForEach-Object { $_.FullName })
  }
  if ($dirs.Count -eq 0) {
    foreach ($root in $WowDir) {
      $addons = Join-Path $root "_forever_\Interface\AddOns"
      if (Test-Path -LiteralPath $addons -PathType Container) { $dirs += (Join-Path $addons $Folder) }
    }
  }
  $dirs | Select-Object -Unique
}

function Update-Addon($m, [string]$Dist) {
  $folder = [string]$m.addon.folder
  $from = Join-Path $Dist $folder
  foreach ($dir in Get-AddonDirs $folder) {
    $pending = @()
    foreach ($f in @($m.addon.files)) {
      $target = Join-Relative $dir ([string]$f.path)
      if ((Test-Path -LiteralPath $target -PathType Leaf) -and (Get-Sha256 $target) -eq $f.sha256) { continue }
      $pending += [pscustomobject]@{ Src = (Join-Relative $from ([string]$f.path)); Target = $target; Tmp = "$target.$PID.ahs-update.tmp"; Sha = $f.sha256 }
    }
    if ($pending.Count -eq 0) { continue }
    try {
      # stage every changed file next to its target and check it, then swap them all in
      foreach ($p in $pending) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $p.Target) | Out-Null
        Copy-Item -LiteralPath $p.Src -Destination $p.Tmp -Force
        if ((Get-Sha256 $p.Tmp) -ne $p.Sha) { throw "$($p.Src) does not match the manifest (publish in progress?)" }
      }
      foreach ($p in $pending) {
        # two Windows users of one PC may do this at the same moment: what counts is that the file is there
        try { Move-Item -LiteralPath $p.Tmp -Destination $p.Target -Force -ErrorAction Stop }
        catch { if (-not (Test-Path -LiteralPath $p.Target -PathType Leaf) -or (Get-Sha256 $p.Target) -ne $p.Sha) { throw } }
      }
      Write-Output ("updated    addon {0} in {1} ({2} files); /reload in game to load it" -f $m.addon.version, $dir, $pending.Count)
      $Run.Updates += "addon $($m.addon.version) installed in $dir"
    } catch {
      Write-Output "update     addon not updated in ${dir}: $($_.Exception.Message)"
      $Run.Errors += "addon not updated in ${dir}: $($_.Exception.Message)"
    } finally {
      foreach ($p in $pending) { Remove-Item -LiteralPath $p.Tmp -Force -ErrorAction SilentlyContinue }
    }
  }
}

function Test-Candidate([string]$Path) {
  # run the new script's -SelfTest in a child PowerShell; throws unless it exits 0 in time
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = (Get-Process -Id $PID).Path
  $psi.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -SelfTest -ShareDir "{1}" -InstallPath "{2}"' -f `
    $Path, $ShareDir.TrimEnd('\'), $InstallPath
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  $child = [System.Diagnostics.Process]::Start($psi)
  if (-not $child.WaitForExit($SelfTestSeconds * 1000)) {
    try { $child.Kill() } catch { }
    throw "its self-test did not finish within $SelfTestSeconds seconds"
  }
  if ($child.ExitCode -ne 0) { throw "its self-test failed (exit code $($child.ExitCode))" }
}

function Update-Script($m, [string]$Dist) {
  # only the installed copy (the one the scheduled task runs) updates itself
  $me = $PSCommandPath
  if (-not $me -or -not $InstallPath) { return }
  if ([IO.Path]::GetFullPath($me) -ne [IO.Path]::GetFullPath($InstallPath)) { return }
  if ((Get-Sha256 $me) -eq $m.uploader.sha256) { return }
  $src = Join-Path $Dist ([string]$m.uploader.path)
  $new = [IO.Path]::ChangeExtension($me, ".new.ps1")   # -File needs a .ps1 name
  try {
    Copy-Item -LiteralPath $src -Destination $new -Force
    if ((Get-Sha256 $new) -ne $m.uploader.sha256) { throw "$src does not match the manifest (publish in progress?)" }
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($new, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) { throw "it does not parse: $($errors[0].Message) (line $($errors[0].Extent.StartLineNumber))" }
    $params = @(if ($ast.ParamBlock) { $ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath } })
    foreach ($p in "ShareDir", "WowDir") {
      if ($params -notcontains $p) { throw "it has no -$p parameter, which the scheduled task passes" }
    }
    Test-Candidate $new
    Copy-Item -LiteralPath $me -Destination "$me.bak" -Force
    Move-Item -LiteralPath $new -Destination $me -Force
    Write-Output "updated    $me from $src (takes effect next run; previous copy kept as $me.bak)"
    $Run.Updates += "script replaced from $src"
  } catch {
    Write-Output "update     script not updated: $($_.Exception.Message)"
    $Run.Errors += "script not updated: $($_.Exception.Message)"
  } finally {
    Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue
  }
}

function Update-FromShare {
  if ($NoUpdate) { return }
  try {
    $dist = Join-Path $ShareDir "dist"
    $m = Read-Manifest $dist
    if (-not $m) { return }
    $Run.Manifest = $m
    Update-Addon $m $dist
    Update-Script $m $dist
  } catch {
    Write-Output "update     skipped: $($_.Exception.Message)"
    $Run.Errors += "update skipped: $($_.Exception.Message)"
  }
}

# --------------------------------------------------------------------------- status

function Get-AddonStatus($m) {
  $folder = "AHSnapshot"
  if ($m) { $folder = [string]$m.addon.folder }
  foreach ($dir in Get-AddonDirs $folder) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
    $version = $null
    $toc = Join-Path $dir "$folder.toc"
    if (Test-Path -LiteralPath $toc -PathType Leaf) {
      $hit = Select-String -LiteralPath $toc -Pattern '^##\s*Version:\s*(\S+)' | Select-Object -First 1
      if ($hit) { $version = $hit.Matches[0].Groups[1].Value }
    }
    $same = $null
    if ($m) {
      $same = $true
      foreach ($f in @($m.addon.files)) {
        $target = Join-Relative $dir ([string]$f.path)
        if (-not (Test-Path -LiteralPath $target -PathType Leaf) -or (Get-Sha256 $target) -ne $f.sha256) { $same = $false }
      }
    }
    [ordered]@{ dir = $dir; version = $version; matches_dist = $same }
  }
}

function Write-Status {
  # <ShareDir>\status\<PC>_<user>.json, read by `ahs.py status`; never stops the run
  try {
    $dir = Join-Path $ShareDir "status"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $file = Join-Path $dir ("{0}_{1}.json" -f $env:COMPUTERNAME, $env:USERNAME)
    $now = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    $prev = $null
    if (Test-Path -LiteralPath $file -PathType Leaf) {
      try { $prev = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json } catch { }
    }
    $m = $Run.Manifest
    $lastUpdate = $null
    if ($Run.Updates.Count -gt 0) { $lastUpdate = [ordered]@{ time = $now; action = ($Run.Updates -join "; ") } }
    elseif ($prev) { $lastUpdate = $prev.last_update }
    $lastError = $null
    if ($Run.Errors.Count -gt 0) { $lastError = [ordered]@{ time = $now; message = ($Run.Errors -join "; ") } }
    elseif ($prev) { $lastError = $prev.last_error }
    $scriptInfo = $null
    if ($PSCommandPath -and (Test-Path -LiteralPath $PSCommandPath -PathType Leaf)) {
      $sha = Get-Sha256 $PSCommandPath   # after a self-update: the copy the next run uses
      $scriptMatches = $null
      if ($m) { $scriptMatches = ($sha -eq $m.uploader.sha256) }
      $scriptInfo = [ordered]@{ path = $PSCommandPath; sha256 = $sha; matches_dist = $scriptMatches
        installed = ([IO.Path]::GetFullPath($PSCommandPath) -eq [IO.Path]::GetFullPath($InstallPath)) }
    }
    $distInfo = $null
    if ($m) { $distInfo = [ordered]@{ published = $m.published; addon_version = $m.addon.version } }
    $status = [ordered]@{
      format = 1
      computer = $env:COMPUTERNAME
      user = $env:USERNAME
      last_run = $now
      powershell = $PSVersionTable.PSVersion.ToString()
      updates = -not $NoUpdate
      script = $scriptInfo
      addon = @(Get-AddonStatus $m)
      dist = $distInfo
      data = [ordered]@{ found = $Run.Found; copied = $Run.Copied }
      errors = @($Run.Errors)
      last_update = $lastUpdate
      last_error = $lastError
    }
    $tmp = "$file.tmp"
    [IO.File]::WriteAllText($tmp, ($status | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $file -Force
  } catch {
    Write-Output "status     not written: $($_.Exception.Message)"
  }
}

# --------------------------------------------------------------------------- scheduled task

function New-UploadTask {
  $q = { param($s) "'" + ($s -replace "'", "''") + "'" }
  $wow = ($WowDir | ForEach-Object { & $q $_ }) -join ","
  $command = "& $(& $q $InstallPath) -ShareDir $(& $q $ShareDir) -WowDir $wow -InstallPath $(& $q $InstallPath) -Watch"
  if ($NoUpdate) { $command += " -NoUpdate" }
  $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
  $ps = Join-Path $PSHOME "powershell.exe"
  # conhost --headless runs PowerShell with no window at all, so a full-screen game keeps focus
  $action = New-ScheduledTaskAction -Execute "conhost.exe" `
    -Argument "--headless `"$ps`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand $encoded"
  # it keeps running; the repetition only starts it again when it has ended. Once a day it is ended, in case it hangs
  $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Days 1) -MultipleInstances IgnoreNew -Priority 7
  $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
  New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "AHSnapshot: $TaskVersion to $ShareDir\raw, and updates the addon from $ShareDir\dist."
}

function Update-Task {
  # a task set up before -Watch existed runs the script every 30 minutes: replace it, once
  if ($Watch -or -not $PSCommandPath -or [IO.Path]::GetFullPath($PSCommandPath) -ne [IO.Path]::GetFullPath($InstallPath)) { return }
  if (-not (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue)) { return }
  $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $task -or ([string]$task.Description).Contains($TaskVersion)) { return }
  try {
    Register-ScheduledTask -TaskName $TaskName -InputObject (New-UploadTask) -Force | Out-Null
    Write-Output "updated    scheduled task '$TaskName': it now $TaskVersion"
    $Run.Updates += "scheduled task now $TaskVersion"
  } catch {
    Write-Output "update     scheduled task not changed: $($_.Exception.Message)"
    $Run.Errors += "scheduled task not changed (run -Install once): $($_.Exception.Message)"
  }
}

# --------------------------------------------------------------------------- a run, and watching

function Invoke-Run {
  # one full run: copy, update, status. Returns the copy's error, if any
  $Run.Found = 0; $Run.Copied = 0; $Run.Updates = @(); $Run.Errors = @(); $Run.Manifest = $null
  $script:CopyFailure = $null
  try { Copy-GameFiles } catch {
    $script:CopyFailure = $_
    $Run.Errors += "copy: $($_.Exception.Message)"
  }
  Update-FromShare
  if ($Run.Copied -gt 0) { $script:NotTold = $true }
  if ($script:NotTold -and (Send-Notice)) {
    $script:NotTold = $false
    Update-FromShare                                                 # its new prices, at once
  }
  Update-Task
  Write-Status
}

function Send-Notice {
  # tell the analysis PC that a file has arrived; it answers when it has read it. True if it did
  $url = if ($Run.Manifest) { [string]$Run.Manifest.notify }
  if (-not $url) { $script:NotTold = $false; return $false }
  try {
    if ($url -notmatch '^https?://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9/_-]*$') { throw "not a valid address: $url" }
    $old = $ProgressPreference; $ProgressPreference = "SilentlyContinue"
    $r = Invoke-WebRequest -Uri $url -Method Post -Body "" -Headers @{ "X-AHSnapshot" = "1" } -UseBasicParsing -TimeoutSec 180
    $ProgressPreference = $old
    Write-Output "told       $url" | Out-Host
    return $r.StatusCode -eq 200
  } catch {
    # not lost: -Watch tries again in a few minutes, and the next import reads the folder anyway
    Write-Output "told       $url did not answer: $($_.Exception.Message)" | Out-Host
    $Run.Errors += "analysis PC not told: $($_.Exception.Message)"
    return $false
  }
}

function Get-GameStamp {
  # changes whenever the game has written one of the files
  $all = foreach ($root in $WowDir) {
    if (Test-Path -LiteralPath $root) {
      Get-ChildItem -Path (Join-Path $root "*\WTF\Account\*\SavedVariables\AHSnapshot.lua") -ErrorAction SilentlyContinue |
        ForEach-Object { "{0}|{1}|{2}" -f $_.FullName, $_.Length, $_.LastWriteTimeUtc.Ticks }
    }
  }
  @($all) -join ";"
}

function Register-Watchers {
  # Windows tells us about every write to a game file; nothing is read until then
  # a folder that can't be watched must not end the script: its files still go with the run every -Minutes
  foreach ($root in $WowDir) {
    if (-not (Test-Path -LiteralPath $root)) { continue }
    foreach ($dir in @(Get-ChildItem -Path (Join-Path $root "*\WTF\Account") -Directory -ErrorAction SilentlyContinue)) {
      try {
        $w = New-Object System.IO.FileSystemWatcher $dir.FullName, "AHSnapshot.lua"
        $w.IncludeSubdirectories = $true
        $w.NotifyFilter = [IO.NotifyFilters]"FileName, LastWrite, Size"
        foreach ($what in "Changed", "Created", "Renamed", "Error") {
          Register-ObjectEvent -InputObject $w -EventName $what -SourceIdentifier "ahs|$([guid]::NewGuid())" | Out-Null
        }
        $w.EnableRaisingEvents = $true
        $w
      } catch { Write-Output "watch      $($dir.FullName): $($_.Exception.Message)" | Out-Host }
    }
  }
}

function Unregister-Watchers($list) {
  Get-EventSubscriber -ErrorAction SilentlyContinue | Where-Object { $_.SourceIdentifier -like "ahs|*" } | Unregister-Event
  Get-Event -ErrorAction SilentlyContinue | Remove-Event -ErrorAction SilentlyContinue
  foreach ($w in @($list)) { if ($w) { $w.Dispose() } }
}

function Watch-GameFiles {
  $mine = if ($PSCommandPath) { Get-Sha256 $PSCommandPath }
  $began = Get-Date
  $watchers = @(Register-Watchers)
  try {
    $done = Get-GameStamp
    Invoke-Run
    while ($true) {
      if ($mine -and (Test-Path -LiteralPath $PSCommandPath) -and (Get-Sha256 $PSCommandPath) -ne $mine) { return }
      $wait = $Minutes * 60
      if ($script:NotTold) { $wait = [Math]::Min($wait, 300) }
      if ($script:CopyFailure) { $wait = 60 }          # the share was away: try again soon, until it is back
      if ($WatchSeconds) {
        $left = $WatchSeconds - ((Get-Date) - $began).TotalSeconds
        if ($left -le 0) { return }
        $wait = [Math]::Min($wait, [Math]::Ceiling($left))
      }
      $saved = Wait-Event -Timeout $wait
      if ($WatchSeconds -and -not $saved -and ((Get-Date) - $began).TotalSeconds -ge $WatchSeconds) { return }
      if ($saved) {
        # the game is still writing: wait until the file has stopped changing
        do {
          Get-Event -ErrorAction SilentlyContinue | Remove-Event -ErrorAction SilentlyContinue
          $now = Get-GameStamp
          Start-Sleep -Seconds 2
        } while ((Get-GameStamp) -ne $now)
        if ($now -eq $done -and -not $script:CopyFailure) { continue }
      } else {
        $now = Get-GameStamp
        Unregister-Watchers $watchers                  # a game or account installed meanwhile is watched too
        $watchers = @(Register-Watchers)
      }
      Invoke-Run
      if (-not $script:CopyFailure) { $done = $now }
    }
  } finally {
    Unregister-Watchers $watchers
  }
}

# --------------------------------------------------------------------------- self-test

if ($SelfTest) {
  # load everything above, check the parameters, copy nothing
  foreach ($f in "Watch-GameFiles", "Invoke-Run", "Send-Notice", "Copy-GameFiles", "Read-Manifest", "Update-FromShare", "Write-Status", "Test-Candidate") {
    if (-not (Get-Command $f -CommandType Function -ErrorAction SilentlyContinue)) { throw "self-test: $f is missing" }
  }
  if ($Minutes -lt 1) { throw "self-test: -Minutes must be at least 1" }
  if (-not $InstallPath -or @($WowDir).Count -eq 0) { throw "self-test: -InstallPath and -WowDir must not be empty" }
  if ($PSVersionTable.PSEdition -ne "Core") { $null = New-UploadTask }     # built, not registered
  Unregister-Watchers @(Register-Watchers)
  Write-Output "self-test ok"
  exit 0
}

# --------------------------------------------------------------------------- install

if ($Install) {
  Assert-ShareDir   # never save a task that points at a folder this user can't reach
  $script = $MyInvocation.MyCommand.Path
  if ([IO.Path]::GetFullPath($script) -ne [IO.Path]::GetFullPath($InstallPath)) {
    # the task always runs its own copy, so it can update itself without touching the source
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $InstallPath) | Out-Null
    Copy-Item -LiteralPath $script -Destination $InstallPath -Force
    Write-Output "Copied this script to $InstallPath"
  }
  # -Force replaces an existing task of the same name, so -Install can be run again safely
  Register-ScheduledTask -TaskName $TaskName -InputObject (New-UploadTask) -Force | Out-Null
  Write-Output "Scheduled task '$TaskName' $TaskVersion. Running once now:"
}

if ($Watch) { Watch-GameFiles } else { Invoke-Run }
if ($script:CopyFailure -and -not $Watch) { throw $script:CopyFailure }
