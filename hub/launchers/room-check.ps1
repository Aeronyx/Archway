<#
  room-check.ps1 - run by room-check.cmd before a launcher starts anything,
  and by change-room.cmd (the "Change room port" shortcut).

  Rooms on archipelago.gg move to a different port now and then, and go to
  sleep when nobody has played for a while. This script checks that the room
  is reachable at the address saved in connection.cmd (one folder up) and that
  it is still the same multiworld. If it is not:

    1. With AP_ROOM_URL set (the room's page on the Archipelago site), it asks
       the site for the room's current port, and if the room is asleep it
       opens the room page - which is what wakes a room - and waits for it to
       come up. The new address is tested and saved without any question.
    2. Only if that does not work (or no room page is saved), a small window
       asks for today's port, tests it and saves it.

  connection.cmd is the one place every launcher, tracker and client reads,
  so all three games follow.

  The check only reads the greeting ("RoomInfo") the server sends to anyone
  who connects. It never logs in as a slot: nobody sees it, no checks are sent.

  Exit codes: 0 = carry on launching, 2 = cancelled by the user.

    -Ask          always show the window, even when the room is fine
    -Root         folder holding connection.cmd (default: the parent of this folder)
    -ApDir        Archipelago install folder (default: C:\ProgramData\Archipelago)
    -WakeSeconds  how long to wait for a sleeping room to come up (default 50)
    -Answers      scripted answers instead of the window, for testing:
                  'save:38281', 'use:38281', 'cancel'
#>
param(
  [switch]$Ask,
  [string]$Root,
  [string]$ApDir = 'C:\ProgramData\Archipelago',
  [int]$WakeSeconds = 50,
  [string[]]$Answers
)

if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$ConnFile = Join-Path $Root 'connection.cmd'
$LogFile  = Join-Path $Root '_logs\room-address.log'
$script:AnswerQueue = New-Object System.Collections.Queue
foreach ($a in @($Answers)) { foreach ($one in ([string]$a -split ',')) { if ($one.Trim()) { $script:AnswerQueue.Enqueue($one.Trim()) } } }
$script:Scripted = [bool]$Answers
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

function Write-Log([string]$text) {
  try {
    $dir = Split-Path -Parent $LogFile
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    Add-Content -LiteralPath $LogFile -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '  ' + $text)
  } catch { }
}

# ---------------------------------------------------------------- connection.cmd
function Read-Conn {
  $t = [IO.File]::ReadAllText($ConnFile)
  $h = ''; $s = ''; $u = ''
  if ($t -match '(?m)^\s*set\s+"AP_HOST=([^"\r\n]*)"')     { $h = $Matches[1].Trim() }
  if ($t -match '(?m)^\s*set\s+"AP_SEED=([^"\r\n]*)"')     { $s = $Matches[1].Trim() }
  if ($t -match '(?m)^\s*set\s+"AP_ROOM_URL=([^"\r\n]*)"') { $u = $Matches[1].Trim() }
  [pscustomobject]@{ Address = $h; Seed = $s; RoomUrl = $u }
}

function Set-ConnValue([string]$name, [string]$value) {
  $t  = [IO.File]::ReadAllText($ConnFile)
  $rx = '(?m)^(\s*set\s+"' + [regex]::Escape($name) + '=)[^"\r\n]*(")'
  if ([regex]::IsMatch($t, $rx)) {
    $n = [regex]::Replace($t, $rx, ('${1}' + $value + '${2}'))
  } else {
    $nl = "`r`n"; if ($t -notmatch "`r`n") { $nl = "`n" }
    $n = $t.TrimEnd("`r", "`n") + $nl + 'set "' + $name + '=' + $value + '"' + $nl
  }
  if ($n -ne $t) { [IO.File]::WriteAllText($ConnFile, $n, (New-Object Text.ASCIIEncoding)) }
}

# ---------------------------------------------------------------- addresses
function Split-Address([string]$a) {
  if ($a -match '^([A-Za-z0-9.\-]+):(\d{1,5})$') {
    $p = [int]$Matches[2]
    if ($p -ge 1 -and $p -le 65535) { return [pscustomobject]@{ Host = $Matches[1]; Port = $p } }
  }
  return $null
}

# Accepts "38281", "archipelago.gg:38281", "/connect archipelago.gg:38281",
# "wss://archipelago.gg:38281" or "Name:pw@archipelago.gg:38281".
function Resolve-Input([string]$text, [string]$currentHost) {
  $t = ([string]$text).Trim()
  $t = $t -replace '^/connect\s+', ''
  $t = $t -replace '^[A-Za-z]+://', ''
  $t = $t -replace '^.*@', ''
  $t = $t -replace '\s', ''
  $t = $t.TrimEnd('/')
  if ($t -match '^\d{1,5}$' -and $currentHost) { $t = $currentHost + ':' + $t }
  if (Split-Address $t) { return $t }
  return $null
}

# A room page link, e.g. https://archipelago.gg/room/AbCdEfGhIjKlMnOpQrStUv
# (plain http is accepted for a test server on this computer only).
function Get-RoomUrls([string]$text) {
  $t = ([string]$text).Trim()
  if ($t -match '^(https?)://([A-Za-z0-9.\-]+)(:\d+)?/room/([A-Za-z0-9_\-]{8,64})') {
    $scheme = $Matches[1].ToLower(); $h = $Matches[2]; $port = [string]$Matches[3]; $id = $Matches[4]
    $local = ($h -eq 'localhost' -or $h -eq '127.0.0.1')
    if ($scheme -eq 'http' -and -not $local) { return $null }
    $base = $scheme + '://' + $h + $port
    return [pscustomobject]@{ Page = "$base/room/$id"; Api = "$base/api/room_status/$id"; HostName = $h; Local = $local }
  }
  return $null
}

# ---------------------------------------------------------------- probing
# Reads the RoomInfo greeting and returns the room's seed name, or $null if the
# greeting could not be read (which is not treated as a failure).
function Get-RoomSeed([string]$h, [int]$p) {
  foreach ($scheme in 'wss', 'ws') {
    $ws  = New-Object System.Net.WebSockets.ClientWebSocket
    $cts = New-Object System.Threading.CancellationTokenSource
    $cts.CancelAfter(6000)
    try {
      $ws.ConnectAsync([Uri]('{0}://{1}:{2}' -f $scheme, $h, $p), $cts.Token).Wait()
      $buf = New-Object byte[] 65536
      $ms  = New-Object IO.MemoryStream
      do {
        $seg  = New-Object 'System.ArraySegment[byte]' -ArgumentList @(, $buf)
        $task = $ws.ReceiveAsync($seg, $cts.Token)
        $task.Wait()
        $ms.Write($buf, 0, $task.Result.Count)
      } until ($task.Result.EndOfMessage -or $ms.Length -gt 1MB)
      try { $ws.CloseOutputAsync('NormalClosure', '', $cts.Token).Wait(1500) | Out-Null } catch { }
      $json = [Text.Encoding]::UTF8.GetString($ms.ToArray())
      if ($json -match '"seed_name"\s*:\s*"([^"]*)"') { return $Matches[1] }
    } catch {
    } finally {
      $ws.Dispose(); $cts.Dispose()
    }
  }
  return $null
}

function Test-Room([string]$address) {
  $r = [pscustomobject]@{ Address = $address; Reachable = $false; Why = ''; Seed = $null }
  $a = Split-Address $address
  if (-not $a) { $r.Why = 'not a valid address'; return $r }
  $tcp = New-Object Net.Sockets.TcpClient
  try {
    $ar = $tcp.BeginConnect($a.Host, $a.Port, $null, $null)
    if (-not $ar.AsyncWaitHandle.WaitOne(5000)) { $r.Why = 'no answer'; return $r }
    $tcp.EndConnect($ar)
    $r.Reachable = $true
  } catch {
    $e = $_.Exception.GetBaseException()
    $r.Why = 'connection failed'
    if ($e -is [Net.Sockets.SocketException]) {
      switch ([string]$e.SocketErrorCode) {
        'ConnectionRefused' { $r.Why = 'connection refused' }
        'TimedOut'          { $r.Why = 'no answer' }
        'HostNotFound'      { $r.Why = 'name not found - is the internet connection down?' }
        'NoData'            { $r.Why = 'name not found - is the internet connection down?' }
        'TryAgain'          { $r.Why = 'name not found - is the internet connection down?' }
        'NetworkUnreachable' { $r.Why = 'no network' }
        'HostUnreachable'   { $r.Why = 'no network' }
      }
    }
    return $r
  } finally {
    $tcp.Close()
  }
  $r.Seed = Get-RoomSeed $a.Host $a.Port
  return $r
}

# unreachable | other-room | ok | ok-unverified  (both "ok" kinds let the launch go ahead)
function Get-Verdict($test, [string]$seed) {
  if (-not $test.Reachable) { return 'unreachable' }
  if ($seed -and $test.Seed -and $test.Seed -ne $seed) { return 'other-room' }
  if ($test.Seed) { return 'ok' }
  return 'ok-unverified'
}

# ---------------------------------------------------------------- the Archipelago site
function Get-Web([string]$url, [int]$timeoutMs = 8000) {
  $req = [Net.HttpWebRequest]::Create($url)
  $req.Method = 'GET'
  $req.Timeout = $timeoutMs
  $req.ReadWriteTimeout = $timeoutMs
  $req.UserAgent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) room-check'
  $req.Accept = 'application/json, text/html'
  $resp = $req.GetResponse()
  try {
    $sr = New-Object IO.StreamReader($resp.GetResponseStream())
    return $sr.ReadToEnd()
  } finally { $resp.Close() }
}

# What the site says the room's port is. Answered = the site replied at all.
function Get-RoomStatus($urls) {
  $r = [pscustomobject]@{ Answered = $false; Port = $null }
  try {
    $json = Get-Web $urls.Api
    $r.Answered = $true
    if ($json -match '"last_port"\s*:\s*(\d{1,5})\b') {
      $p = [int]$Matches[1]
      if ($p -ge 1 -and $p -le 65535) { $r.Port = $p }
    }
  } catch { }
  return $r
}

# Opening the room page is what makes the site start a sleeping room.
function Wake-Room($urls) {
  try { [void](Get-Web $urls.Page 12000); return $true } catch { return $false }
}

# ---------------------------------------------------------------- small UI helpers
function Initialize-Ui {
  if ($script:UiReady) { return }
  Add-Type -AssemblyName System.Windows.Forms
  Add-Type -AssemblyName System.Drawing
  [Windows.Forms.Application]::EnableVisualStyles()
  # The shortcuts start their launcher minimised, and Windows applies that state to the
  # first window this process shows. Let an invisible throwaway window take it, so the
  # real ones open normally.
  $first = New-Object Windows.Forms.Form
  $first.ShowInTaskbar = $false
  $first.FormBorderStyle = 'None'
  $first.Opacity = 0
  $first.Size = New-Object Drawing.Size(1, 1)
  $first.Show(); $first.Close(); $first.Dispose()
  $script:UiReady = $true
}

# Progress text: in the port window if it is open, otherwise in a small window of its own.
function Set-Status([string]$text) {
  if ($script:Scripted) { Write-Host ('[status] ' + $text); return }
  if ($script:DialogLabel) {
    $script:DialogLabel.Text = $text
    $script:DialogForm.Refresh()
    return
  }
  Initialize-Ui
  if (-not $script:StatusForm) {
    $f = New-Object Windows.Forms.Form
    $f.Text = 'Archipelago room'
    $f.Font = New-Object Drawing.Font('Segoe UI', 10)
    $f.StartPosition = 'CenterScreen'
    $f.FormBorderStyle = 'FixedDialog'
    $f.ControlBox = $false
    $f.TopMost = $true
    $f.ClientSize = New-Object Drawing.Size(470, 92)
    $l = New-Object Windows.Forms.Label
    $l.Location = New-Object Drawing.Point(18, 18)
    $l.Size = New-Object Drawing.Size(434, 60)
    $f.Controls.Add($l)
    $script:StatusForm = $f
    $script:StatusLabel = $l
    $f.Show()
  }
  $script:StatusLabel.Text = $text
  $script:StatusForm.Refresh()
  [Windows.Forms.Application]::DoEvents()
}

function Close-Status {
  if ($script:StatusForm) { $script:StatusForm.Close(); $script:StatusForm.Dispose(); $script:StatusForm = $null }
}

function Wait-Ms([int]$ms) {
  $end = (Get-Date).AddMilliseconds($ms)
  while ((Get-Date) -lt $end) {
    Start-Sleep -Milliseconds 100
    if ($script:UiReady) { [Windows.Forms.Application]::DoEvents() }
  }
}

# ---------------------------------------------------------------- finding the room by itself
# Uses the room page to find the room's current address, waking the room if needed.
# $knownBad = an address already known not to work. Returns $null if the room was not found.
function Find-Room($urls, [string]$knownBad) {
  if (-not $urls) { return $null }
  $apHost = $script:CurHost
  if (-not $urls.Local) { $apHost = $urls.HostName }

  Set-Status "Looking up the room's current port on the Archipelago site ..."
  $st = Get-RoomStatus $urls
  if ($st.Port) {
    $addr = $apHost + ':' + $st.Port
    if ($addr -ne $knownBad) {
      $t = Test-Room $addr
      if ((Get-Verdict $t $script:Seed) -like 'ok*') { return [pscustomobject]@{ Address = $addr; Test = $t; Woken = $false } }
    }
  }

  $waking = 'The room is not answering - it is probably asleep. Opening its page to wake it up; this can take up to a minute ...'
  if ($st.Answered) { Set-Status $waking } else { Set-Status 'The Archipelago site did not answer - trying once more ...' }
  $woke = Wake-Room $urls
  if (-not $woke -and -not $st.Answered) { return $null }      # the site itself is not reachable
  if (-not $st.Answered) { Set-Status $waking }
  $deadline = (Get-Date).AddSeconds($WakeSeconds)
  while ((Get-Date) -lt $deadline) {
    Wait-Ms 2500
    $st = Get-RoomStatus $urls
    if (-not $st.Port) { continue }
    $addr = $apHost + ':' + $st.Port
    $t = Test-Room $addr
    if ((Get-Verdict $t $script:Seed) -like 'ok*') { return [pscustomobject]@{ Address = $addr; Test = $t; Woken = $true } }
  }
  return $null
}

# ---------------------------------------------------------------- files that carry the address
# The SOTN patch file stores the server address the BizHawk Client connects to.
function Set-PatchServer([string]$path, [string]$addr) {
  Add-Type -AssemblyName System.IO.Compression
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $json = $null
  $zip = [IO.Compression.ZipFile]::OpenRead($path)
  try {
    $e = $zip.GetEntry('archipelago.json')
    if ($e) { $sr = New-Object IO.StreamReader($e.Open(), [Text.Encoding]::UTF8); $json = $sr.ReadToEnd(); $sr.Dispose() }
  } finally { $zip.Dispose() }
  if (-not $json) { return }
  $rx = '("server"\s*:\s*")[^"]*(")'
  if ($json -notmatch $rx) { return }
  $newJson = [regex]::Replace($json, $rx, ('${1}' + $addr + '${2}'))
  if ($newJson -eq $json) { return }

  # keep one copy of the patch exactly as it was issued
  $bakDir = Join-Path $Root '_backups'
  if (-not (Test-Path $bakDir)) { New-Item -ItemType Directory -Path $bakDir | Out-Null }
  $bak = Join-Path $bakDir ([IO.Path]::GetFileName($path) + '.original')
  if (-not (Test-Path $bak)) { Copy-Item -LiteralPath $path -Destination $bak }

  # rewrite a copy, verify it, then swap it in
  $tmp = $path + '.tmp'
  Copy-Item -LiteralPath $path -Destination $tmp -Force
  $zip = [IO.Compression.ZipFile]::Open($tmp, 'Update')
  try {
    $zip.GetEntry('archipelago.json').Delete()
    $ne = $zip.CreateEntry('archipelago.json')
    $sw = New-Object IO.StreamWriter($ne.Open(), (New-Object Text.UTF8Encoding($false)))
    $sw.Write($newJson); $sw.Dispose()
  } finally { $zip.Dispose() }

  $read = {
    param($file)
    $h = @{}
    $z = [IO.Compression.ZipFile]::OpenRead($file)
    try {
      foreach ($en in $z.Entries) {
        $m = New-Object IO.MemoryStream; $st = $en.Open(); $st.CopyTo($m); $st.Dispose()
        $h[$en.FullName] = [Convert]::ToBase64String($m.ToArray())
      }
    } finally { $z.Dispose() }
    $h
  }
  $before = & $read $path
  $after  = & $read $tmp
  $ok = ($before.Count -eq $after.Count)
  foreach ($k in $before.Keys) {
    if ($k -eq 'archipelago.json') { continue }
    if ($after[$k] -ne $before[$k]) { $ok = $false }
  }
  $wanted = [Convert]::ToBase64String((New-Object Text.UTF8Encoding($false)).GetBytes($newJson))
  if ($after['archipelago.json'] -ne $wanted) { $ok = $false }
  if (-not $ok) { Remove-Item -LiteralPath $tmp -Force; throw "rewritten patch did not verify: $path" }
  Move-Item -LiteralPath $tmp -Destination $path -Force
  Write-Log ("patch server set to $addr in " + [IO.Path]::GetFileName($path))
}

# Brings everything that keeps its own copy of the address in line with connection.cmd.
function Sync-Derived([string]$addr) {
  if (-not (Split-Address $addr)) { return }
  # 1. SOTN patch file(s)
  $sotn = Join-Path $Root 'SOTN'
  if (Test-Path $sotn) {
    foreach ($p in Get-ChildItem -LiteralPath $sotn -Filter '*.apsotn' -File) {
      try { Set-PatchServer $p.FullName $addr } catch { Write-Log ("could not update " + $p.Name + ": " + $_.Exception.Message) }
    }
  }
  # 2. SM64AP-Launcher's saved launch options (only used if the game is started from that launcher)
  $cfg = Join-Path $Root 'SM64\Launcher\SM64APLauncher_config.json'
  if (Test-Path $cfg) {
    try {
      $t = [IO.File]::ReadAllText($cfg)
      $n = [regex]::Replace($t, '(--sm64ap_ip\s+)[^\s"\\]+', ('${1}' + $addr))
      if ($n -ne $t) { [IO.File]::WriteAllText($cfg, $n, (New-Object Text.UTF8Encoding($false))) }
    } catch { Write-Log ("could not update SM64APLauncher_config.json: " + $_.Exception.Message) }
  }
}

function Save-Address([string]$new, [string]$how = 'typed in') {
  $old = (Read-Conn).Address
  if ($new -eq $old) { return }
  Set-ConnValue 'AP_HOST' $new
  Write-Log "room address changed: $old -> $new ($how)"
  # Archipelago's own "last address" (pre-fills the address bar of its clients):
  # only touched if it still points at the old address of this room.
  $ps = Join-Path $ApDir '_persistent_storage.yaml'
  if ($old -and (Test-Path $ps)) {
    try {
      $t = [IO.File]::ReadAllText($ps)
      $rx = '(?m)^(\s*last_server_address:\s*(?:[^\r\n@]*@)?)' + [regex]::Escape($old) + '(\s*)$'
      $n = [regex]::Replace($t, $rx, ('${1}' + $new + '${2}'))
      if ($n -ne $t) { [IO.File]::WriteAllText($ps, $n) }
    } catch { Write-Log ("could not update _persistent_storage.yaml: " + $_.Exception.Message) }
  }
}

function Save-Seed($test) {
  if (-not $script:Seed -and $test -and $test.Seed) { Set-ConnValue 'AP_SEED' $test.Seed; $script:Seed = $test.Seed }
}

# ---------------------------------------------------------------- one attempt = one press of a button
function Invoke-Attempt([string]$action, [string]$text) {
  # a room page link: remember it and let it find the room
  $urls = Get-RoomUrls $text
  if ($urls) {
    $found = Find-Room $urls ''
    if (-not $found) {
      return @{ Done = $false; Message = "Couldn't find your room through that link (the Archipelago site may be down, or it is the page of a different multiworld). The link was not saved.`r`n`r`nType today's port instead." }
    }
    Set-ConnValue 'AP_ROOM_URL' $urls.Page
    $script:RoomUrl = $urls.Page
    Write-Log ('room page saved: ' + $urls.Page)
    Save-Address $found.Address 'found through the room page'
    Save-Seed $found.Test
    return @{ Done = $true; Address = $found.Address; Tested = $true }
  }

  $new = Resolve-Input $text $script:CurHost
  if (-not $new) {
    return @{ Done = $false; Message = "`"$text`" is not a port number.`r`n`r`nType just the digits of today's port, for example 38281. A full address such as archipelago.gg:38281, or the link to the room's page, works too." }
  }
  if ($action -eq 'use') {
    Save-Address $new 'typed in, not tested'
    return @{ Done = $true; Address = $new; Tested = $false }
  }
  $t = Test-Room $new
  switch (Get-Verdict $t $script:Seed) {
    'unreachable' {
      return @{ Done = $false; Message = "Couldn't reach $new ($($t.Why)).`r`n`r`nCheck the number. If it is right, the room is asleep: it wakes up when someone opens the room's page on the Archipelago site. Then press `"Test and save`" again." }
    }
    'other-room' {
      return @{ Done = $false; Message = "$new answers, but it is a different multiworld, not yours.`r`n`r`nCheck the number and try again." }
    }
    default {
      Save-Address $new
      Save-Seed $t
      return @{ Done = $true; Address = $new; Tested = $true }
    }
  }
}

# ---------------------------------------------------------------- the window
function Show-RoomDialog([string]$message, [string]$boxText) {
  if ($script:Scripted) {
    # scripted run: no window
    Write-Host ('[dialog] ' + ($message -replace '\s+', ' '))
    while ($true) {
      if ($script:AnswerQueue.Count -eq 0) { return $null }
      $a = [string]$script:AnswerQueue.Dequeue()
      if ($a -eq 'cancel') { return $null }
      $parts = $a -split ':', 2
      $res = Invoke-Attempt $parts[0] $parts[1]
      if ($res.Done) { return $res }
      Write-Host ('[dialog] ' + ($res.Message -replace '\s+', ' '))
    }
  }

  Initialize-Ui
  $script:DialogResult = $null
  $script:Busy = $false

  $form = New-Object Windows.Forms.Form
  $form.Text = 'Archipelago room'
  $form.Font = New-Object Drawing.Font('Segoe UI', 10)
  $form.StartPosition = 'CenterScreen'
  $form.FormBorderStyle = 'FixedDialog'
  $form.MaximizeBox = $false
  $form.MinimizeBox = $false
  $form.TopMost = $true
  $form.ClientSize = New-Object Drawing.Size(540, 286)

  $lbl = New-Object Windows.Forms.Label
  $lbl.Location = New-Object Drawing.Point(18, 16)
  $lbl.Size = New-Object Drawing.Size(504, 156)
  $lbl.Text = $message
  $form.Controls.Add($lbl)

  $lbl2 = New-Object Windows.Forms.Label
  $lbl2.Location = New-Object Drawing.Point(18, 187)
  $lbl2.AutoSize = $true
  $lbl2.Text = "Today's port:"
  $form.Controls.Add($lbl2)

  $box = New-Object Windows.Forms.TextBox
  $box.Location = New-Object Drawing.Point(124, 184)
  $box.Size = New-Object Drawing.Size(398, 26)
  $box.Text = $boxText
  $form.Controls.Add($box)

  $ok = New-Object Windows.Forms.Button
  $ok.Location = New-Object Drawing.Point(18, 236)
  $ok.Size = New-Object Drawing.Size(140, 32)
  $ok.Text = 'Test and save'
  $form.Controls.Add($ok)

  $use = New-Object Windows.Forms.Button
  $use.Location = New-Object Drawing.Point(168, 236)
  $use.Size = New-Object Drawing.Size(170, 32)
  $use.Text = 'Use without testing'
  $form.Controls.Add($use)

  $cancel = New-Object Windows.Forms.Button
  $cancel.Location = New-Object Drawing.Point(422, 236)
  $cancel.Size = New-Object Drawing.Size(100, 32)
  $cancel.Text = 'Cancel'
  $cancel.DialogResult = [Windows.Forms.DialogResult]::Cancel
  $form.Controls.Add($cancel)

  $form.AcceptButton = $ok
  $form.CancelButton = $cancel

  $attempt = {
    param($action)
    if ($script:Busy) { return }
    $script:Busy = $true
    $done = $false
    try {
      $ok.Enabled = $false; $use.Enabled = $false; $cancel.Enabled = $false
      if ($action -eq 'save') { $lbl.Text = 'Testing ' + $box.Text.Trim() + ' ...'; $form.Refresh() }
      $res = Invoke-Attempt $action $box.Text
      if ($res.Done) { $script:DialogResult = $res; $done = $true } else { $lbl.Text = $res.Message }
    } catch {
      $lbl.Text = 'Something went wrong: ' + $_.Exception.Message
    } finally {
      $script:Busy = $false
      $ok.Enabled = $true; $use.Enabled = $true; $cancel.Enabled = $true
    }
    if ($done) { $form.Close() } else { $box.Focus() | Out-Null; $box.SelectAll() }
  }
  $ok.Add_Click({ & $attempt 'save' })
  $use.Add_Click({ & $attempt 'use' })
  # while a test is running the window must stay open
  $form.Add_FormClosing({ if ($script:Busy) { $_.Cancel = $true } })
  $form.Add_Shown({
    if ($form.WindowState -ne [Windows.Forms.FormWindowState]::Normal) { $form.WindowState = [Windows.Forms.FormWindowState]::Normal }
    $form.Activate(); $box.Focus() | Out-Null; $box.SelectAll()
  })

  $script:DialogLabel = $lbl
  $script:DialogForm = $form
  [void]$form.ShowDialog()
  $script:DialogLabel = $null
  $script:DialogForm = $null
  $form.Dispose()
  return $script:DialogResult
}

function Show-Info([string]$text) {
  if ($script:Scripted) { Write-Host ('[info] ' + ($text -replace '\s+', ' ')); return }
  Initialize-Ui
  $owner = New-Object Windows.Forms.Form
  $owner.TopMost = $true
  [void][Windows.Forms.MessageBox]::Show($owner, $text, 'Archipelago room', 'OK', 'Information')
  $owner.Dispose()
}

# ---------------------------------------------------------------- main
try {
  $conn = Read-Conn
  $cur  = $conn.Address
  $start = $cur
  $script:Seed = $conn.Seed
  $script:RoomUrl = $conn.RoomUrl
  $script:CurHost = 'archipelago.gg'
  $parts = Split-Address $cur
  if ($parts) { $script:CurHost = $parts.Host }

  $test    = Test-Room $cur
  $verdict = Get-Verdict $test $script:Seed

  # not reachable, or somebody else's room: try to find it through the room page first
  $urls = Get-RoomUrls $script:RoomUrl
  $autoNote = ''
  if ($verdict -notlike 'ok*' -and $urls) {
    $found = Find-Room $urls $cur
    Close-Status
    if ($found) {
      $how = 'found through the room page'
      if ($found.Woken) { $how = 'room woken up and found through the room page' }
      Save-Address $found.Address $how
      Save-Seed $found.Test
      Write-Host "Room found at $($found.Address) ($how)."
      $autoNote = "The room was no longer at $cur. It was found at $($found.Address) through its page and saved.`r`n`r`n"
      $cur = $found.Address; $parts = Split-Address $cur
      $test = $found.Test; $verdict = Get-Verdict $test $script:Seed
    } else {
      Write-Log "room not reachable at $cur and not found through the room page"
      $autoNote = 'FAILED'
    }
  }

  if ($verdict -like 'ok*' -and -not $Ask) {
    Save-Seed $test
    Sync-Derived $cur
    Write-Host "Room $cur is reachable."
    exit 0
  }

  $apply = "Type today's port and press `"Test and save`". Every game, tracker and client started from these shortcuts will then use it."
  $extra = ''
  if ($autoNote -eq 'FAILED') {
    $extra = "`r`n`r`nLooking it up through the room's page did not work either - the room did not come up, or the Archipelago site is not answering."
  } elseif (-not $urls) {
    $extra = "`r`n`r`nTip: paste the link to the room's page here once, and from then on the port is looked up automatically."
  }
  switch ($verdict) {
    'unreachable' { $msg = "Couldn't reach your multiworld room at $cur ($($test.Why)).`r`n`r`n$apply$extra" }
    'other-room'  { $msg = "$cur is answering, but with a different multiworld. Your room has moved to another port.`r`n`r`n$apply$extra" }
    'ok'          { $msg = "Your room at $cur is reachable and is the right multiworld.`r`n`r`nType a different port here only if the room has moved." }
    default       { $msg = "Your room at $cur is reachable.`r`n`r`nType a different port here only if the room has moved." }
  }
  if ($verdict -like 'ok*') {
    if ($autoNote -and $autoNote -ne 'FAILED') { $msg = $autoNote + $msg }
    elseif (-not $urls) { $msg = $msg + $extra }
  }
  $boxText = ''
  if ($parts) { $boxText = [string]$parts.Port }

  $res = Show-RoomDialog $msg $boxText
  if (-not $res) {
    Write-Host 'Cancelled.'
    # in -Ask mode a room that was found automatically has already been saved: keep everything in step
    if ($Ask -and $verdict -like 'ok*') { Sync-Derived (Read-Conn).Address }
    exit 2
  }

  $now = (Read-Conn).Address
  Sync-Derived $now
  Write-Host "Room address in use: $now"
  if ($Ask) {
    if ($now -eq $start) {
      Show-Info "No change: the room address is still $now."
    } else {
      Show-Info "Saved. Everything started from the shortcuts now uses $now.`r`n`r`nAnything that is already open keeps the old address until you restart it (in an Archipelago client window you can also type the new address into the bar at the top and press Connect)."
    }
  }
  exit 0
} catch {
  # never block a launch because the check itself broke
  Close-Status
  Write-Log ('room-check failed: ' + $_.Exception.Message)
  Write-Host ('Room check failed: ' + $_.Exception.Message)
  exit 0
}
