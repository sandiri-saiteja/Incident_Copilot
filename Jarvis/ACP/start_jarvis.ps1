
$ErrorActionPreference = "Stop"

$root = $PSScriptRoot

$keyFile = "$env:LOCALAPPDATA\JarvisACP\api-key.enc"

$python = Join-Path $root ".venv\Scripts\python.exe"

$adapter = Join-Path $root "jarvis_acp.py"

try {

    if (-not (Test-Path $keyFile)) {
        throw "Encrypted API key file not found."
    }

    if (-not (Test-Path $python)) {
        throw "Python virtual environment not found."
    }

    if (-not (Test-Path $adapter)) {
        throw "Jarvis ACP adapter not found."
    }

    $secureKey = Get-Content $keyFile |
        ConvertTo-SecureString

    $env:JARVIS_API_KEY = `
        [System.Net.NetworkCredential]::new(
            "",
            $secureKey
        ).Password

    & $python -u $adapter

    exit $LASTEXITCODE

}
catch {

    [Console]::Error.WriteLine(
        "[JARVIS] " + $_.Exception.Message
    )

    exit 1

}
finally {

    Remove-Item Env:JARVIS_API_KEY `
        -ErrorAction SilentlyContinue

}
