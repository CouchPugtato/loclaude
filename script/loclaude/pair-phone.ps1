$ErrorActionPreference = 'Stop'
$ts = "$env:ProgramFiles\Tailscale\tailscale.exe"
try {
    $state = & $ts status --json | ConvertFrom-Json
    if ($state.BackendState -ne 'Running') { throw 'Log in to Tailscale on this PC, then reopen Loclaude Pair Phone.' }
    $dns = $state.Self.DNSName.TrimEnd('.')
    if ($dns -notmatch '^[a-z0-9.-]+\.ts\.net$') { throw 'Enable MagicDNS in Tailscale and retry.' }
    $local = opencode.cmd service status
    if ($local -notmatch '^http://127\.0\.0\.1:\d+$') { throw 'Start Loclaude and check the local service address.' }
    $config = & $ts serve status --json | ConvertFrom-Json
    if ($LASTEXITCODE) { throw 'Cannot read Tailscale Serve settings.' }
    $site = "${dns}:443"
    if ($config.AllowFunnel.$site) { throw 'Public Funnel is enabled on this address. Use a private endpoint.' }
    if ($config.TCP.'443') {
        if ($config.Web.$site.Handlers.'/'.Proxy.TrimEnd('/') -ne $local) { throw 'Port 443 already serves another application.' }
    } else {
        & $ts serve --bg --https=443 $local
        if ($LASTEXITCODE) { throw 'Enable Tailscale Serve using the link above, then retry.' }
    }
    $url = "https://$dns"
    $code = curl.exe --silent --show-error --max-time 30 --output NUL --write-out '%{http_code}' "$url/"
    if ($code -notmatch '^(2\d\d|3\d\d|401|403)$') { throw 'Private HTTPS is not ready. Check Tailscale and retry.' }
    Write-Host 'Open OpenCode on your iPhone and scan the one-time QR code. Keep it private.'
    opencode.cmd pair --url $url
    if ($LASTEXITCODE) { throw 'OpenCode could not create the pairing code.' }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Yellow
}
Read-Host 'Press Enter to close' | Out-Null
