# Windows PowerShell 5.1 / PowerShell 7. Only trust the upstream portable workflow.
[CmdletBinding()]
param([long]$RunId = 0, [ValidateSet('native/cloud','main')][string]$Branch = 'native/cloud')
$ErrorActionPreference = 'Stop'
$repo = 'Tonkic/QuantCanvas'
$gh = (Get-Command gh.exe -CommandType Application -ErrorAction Stop).Source
$root = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $root 'runtime'
$files = @('quantcanvas-desktop.exe','quantcanvas-server.exe','commit.txt')
function Api([string]$endpoint) {
    $raw = & $gh api --hostname github.com "repos/$repo/actions/$endpoint"
    if ($LASTEXITCODE) { throw 'GitHub request failed. Check gh auth status.' }
    return ($raw | ConvertFrom-Json)
}
if ($RunId -eq 0) {
    $filter = [Uri]::EscapeDataString($Branch)
    $result = Api "workflows/portable.yml/runs?branch=$filter&event=push&status=success&per_page=1"
    $RunId = $result.workflow_runs[0].id
}
if ($RunId -le 0) { throw 'No matching successful build.' }
$run = Api "runs/$RunId"
if ($run.conclusion -ne 'success' -or $run.path -cne '.github/workflows/portable.yml' -or
    $run.event -notin @('push','workflow_dispatch') -or $run.head_branch -cne $Branch -or
    $run.head_repository.full_name -ine $repo -or $run.head_sha -notmatch '^[a-f0-9]{40}$') {
    throw 'Unexpected GitHub workflow, source branch or result.'
}
$assets = @((Api "runs/$RunId/artifacts").artifacts | Where-Object { $_.name -ceq 'QuantCanvas-windows-x64' -and !$_.expired })
if ($assets.Count -ne 1) { throw 'Expected one unexpired Windows artifact. Re-run the portable workflow.' }
$asset = $assets[0]
if ($asset.digest -notmatch '^sha256:[0-9a-f]{64}$' -or $asset.workflow_run.head_sha -ne $run.head_sha -or
    $asset.workflow_run.id -ne $RunId -or $asset.size_in_bytes -gt 128MB) { throw 'Invalid artifact metadata.' }
if (Test-Path -LiteralPath $dest) {
    $current = Get-Item -LiteralPath $dest -Force
    if (!$current.PSIsContainer -or ($current.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Invalid runtime directory.' }
    foreach ($item in (Get-ChildItem -LiteralPath $dest -Force)) {
        if ($item.PSIsContainer -or $item.Name -notin $files -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Unknown runtime contents. Move custom files out of runtime before updating.'
        }
    }
}
if (Get-Process quantcanvas-server,quantcanvas-desktop -ErrorAction SilentlyContinue | Where-Object { $_.Path -and (Split-Path $_.Path -Parent) -eq $dest }) { throw 'Close the running QuantCanvas programs first.' }
$stage = Join-Path $root ('.qc-install-' + [guid]::NewGuid())
$zip = Join-Path $stage 'download.zip'
$next = Join-Path $stage 'next'
$old = Join-Path $stage 'previous'
[void][IO.Directory]::CreateDirectory($next)
try {
    Write-Host "Downloading $repo $Branch $($run.head_sha) (run $RunId)"
    # PowerShell 5.x redirection is text-only. Copy raw ZIP bytes instead.
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $gh
    $info.Arguments = "api --hostname github.com repos/$repo/actions/artifacts/$([long]$asset.id)/zip"
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $p = [Diagnostics.Process]::Start($info)
    try {
        $file = [IO.File]::Create($zip)
        try { $p.StandardOutput.BaseStream.CopyTo($file) } finally { $file.Dispose() }
        $p.WaitForExit()
        if ($p.ExitCode) { throw 'Artifact download failed.' }
    } finally { $p.Dispose() }
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
    if ((Get-Item -LiteralPath $zip).Length -ne $asset.size_in_bytes -or "sha256:$hash" -ne $asset.digest) { throw 'Archive SHA-256 or size mismatch.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($file in $files) {
            $entries = @($archive.Entries | Where-Object { $_.FullName -ceq "runtime/$file" })
            if ($entries.Count -ne 1 -or $entries[0].Length -le 0 -or $entries[0].Length -gt 100MB) { throw "Invalid package entry: $file" }
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[0],(Join-Path $next $file))
        }
    } finally { $archive.Dispose() }
    if ((Get-Content -Raw -LiteralPath (Join-Path $next 'commit.txt')).Trim() -cne $run.head_sha) { throw 'Package revision mismatch.' }
    if (Test-Path -LiteralPath $dest) { [IO.Directory]::Move($dest,$old) }
    try { [IO.Directory]::Move($next,$dest) } catch {
        if (Test-Path -LiteralPath $old) { [IO.Directory]::Move($old,$dest) }
        throw
    }
    Write-Host "Installed $dest (verified SHA-256 $hash)"
    if (Test-Path -LiteralPath $old) { Remove-Item -Recurse -Force -LiteralPath $old }
} finally {
    if (!(Test-Path -LiteralPath $old)) { Remove-Item -Recurse -Force -LiteralPath $stage }
    else { Write-Warning "Previous runtime retained at $old" }
}
