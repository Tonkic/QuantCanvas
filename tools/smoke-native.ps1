param([Parameter(Mandatory=$true)][string]$Server)
$ErrorActionPreference = 'Stop'
$root = Join-Path ([IO.Path]::GetTempPath()) ('qc-native-' + [guid]::NewGuid())
[void][IO.Directory]::CreateDirectory($root)
$start = New-Object Diagnostics.ProcessStartInfo
$start.FileName = (Resolve-Path -LiteralPath $Server).Path
$start.Arguments = '--standalone'
$start.UseShellExecute = $false
$start.RedirectStandardOutput = $true
$start.WorkingDirectory = $root
$start.EnvironmentVariables.Remove('QUANTCANVAS_MASTER_KEY')
$start.EnvironmentVariables['QUANTCANVAS_DATA_DIR'] = $root
$start.EnvironmentVariables['QUANTCANVAS_HISTORY_DIR'] = Join-Path $root 'history'
$start.EnvironmentVariables['QUANTCANVAS_NATIVE_PORT'] = '0'
$proc = [Diagnostics.Process]::Start($start)
try {
    $line = $proc.StandardOutput.ReadLineAsync()
    if (!$line.Wait(15000) -or $line.Result -notmatch '^QuantCanvas Native (127\.0\.0\.1:\d+)$') { throw 'Server startup failed' }
    $url = 'http://' + $Matches[1]
    $session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
    function Request($path, $body = $null, $expected = 200, $origin = $url) {
        $headers = @{ Origin = $origin }
        if ($csrf) { $headers['X-CSRF-Token'] = $csrf }
        $options = @{Uri="$url/api/$path";WebSession=$session;TimeoutSec=10;Headers=$headers;UseBasicParsing=$true}
        if ($null -ne $body) {
            $options.Method = 'POST'; $options.ContentType = 'application/json'; $options.Body = ($body | ConvertTo-Json -Depth 6 -Compress)
        }
        try { $res = Invoke-WebRequest @options } catch {
            if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq $expected) { return }
            throw
        }
        if ([int]$res.StatusCode -ne $expected) { throw "Unexpected response to $path" }
        return ($res.Content | ConvertFrom-Json)
    }
    $csrf = $null
    if (!(Request 'auth/status').setup_required) { throw 'Expected empty identity store' }
    $credentials = @{username='fixture'; password=([guid]::NewGuid().ToString())}
    Request 'auth/bootstrap' $credentials 403 'https://invalid.example'
    Request 'auth/bootstrap' $credentials | Out-Null
    Request 'auth/bootstrap' $credentials 409
    Request 'auth/login' @{username='fixture';password='incorrect-password'} 401
    Request 'auth/login' $credentials | Out-Null
    if ((Request 'auth/me').username -ne 'fixture') { throw 'Login failed' }
    $create = @{market=@{source='kraken';symbol='BTC/USD';timeframe='1m'};auto=$false}
    Request 'native/paper' $create 403
    $csrf = $session.Cookies.GetCookies([Uri]$url)['qc_csrf'].Value
    if (!(Request 'native/paper' $create).id) { throw 'Paper creation failed' }
    Request 'auth/logout' @{} | Out-Null
    Request 'native/paper' $null 401
    Write-Output 'Standalone account, cookie, CSRF and Paper checks passed.'
} finally {
    if (!$proc.HasExited) { $proc.Kill(); $proc.WaitForExit() }
    $proc.Dispose()
    Remove-Item -LiteralPath $root -Recurse -Force
}
