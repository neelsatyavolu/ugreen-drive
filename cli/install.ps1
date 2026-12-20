# Install ugd, the Ugreen Drive command-line tool, on Windows (PowerShell 5.1 or later):
#   irm https://raw.githubusercontent.com/neelsatyavolu/ugreen-drive/main/cli/install.ps1 | iex
# Puts ugd.exe in %LOCALAPPDATA%\Programs\ugd (or $env:UGD_INSTALL_DIR) and adds that folder
# to your user PATH. Run it again to update. Optional: $env:UGD_VERSION = "1.2.3" to pin a release.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Fail($msg) { Write-Host "ugd install: $msg" -ForegroundColor Red; throw "ugd install failed" }

$repo = 'neelsatyavolu/ugreen-drive'
$arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
switch ($arch) {
  'AMD64' { $goarch = 'amd64' }
  'ARM64' { $goarch = 'arm64' }
  default { Fail "unsupported CPU $arch (ugd runs on 64-bit Intel/AMD or ARM)." }
}
$base = if ($env:UGD_VERSION) { "https://github.com/$repo/releases/download/v$($env:UGD_VERSION)" }
        else { "https://github.com/$repo/releases/latest/download" }
$asset = "ugd-windows-$goarch.exe"
$dest = if ($env:UGD_INSTALL_DIR) { $env:UGD_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\ugd' }

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("ugd-" + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
  try {
    Invoke-WebRequest -UseBasicParsing "$base/$asset" -OutFile (Join-Path $tmp $asset)
    Invoke-WebRequest -UseBasicParsing "$base/SHA256SUMS" -OutFile (Join-Path $tmp 'SHA256SUMS')
  } catch { Fail "download failed ($base/$asset): $($_.Exception.Message)" }

  $line = Get-Content (Join-Path $tmp 'SHA256SUMS') | Where-Object { $_ -match "\s\*?$([regex]::Escape($asset))$" } | Select-Object -First 1
  if (-not $line) { Fail "$asset isn't listed in SHA256SUMS." }
  $want = ($line -split '\s+')[0].ToLower()
  $got = (Get-FileHash -Algorithm SHA256 (Join-Path $tmp $asset)).Hash.ToLower()
  if ($want -ne $got) { Fail "checksum mismatch, refusing to install." }

  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  $exe = Join-Path $dest 'ugd.exe'
  try { Move-Item -Force (Join-Path $tmp $asset) $exe }
  catch { Fail "couldn't replace $exe. Close any window running ugd and try again." }
} finally {
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$parts = @($userPath -split ';' | Where-Object { $_ })
if ($parts -notcontains $dest) {
  [Environment]::SetEnvironmentVariable('Path', (($parts + $dest) -join ';'), 'User')
  $env:Path = "$env:Path;$dest"
  $note = "Added $dest to your PATH. Open a new terminal window to use ugd there."
}
Write-Host "Installed $(& $exe version)"
if ($note) { Write-Host $note }
