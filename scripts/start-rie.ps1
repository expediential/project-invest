param(
    [string]$Python = ".\.venv\Scripts\python.exe",
    [string]$Data = "runtime\crypto_paper",
    [string]$Config = "deploy\rie.example.toml",
    [int]$Port = 8041
)
$ErrorActionPreference = "Stop"
$oldKey = $env:RIE_TOKEN
$oldPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Resolve-Path (Join-Path $PSScriptRoot "..\src")).Path
    if (!$oldKey) {
        $env:RIE_TOKEN = & $Python -c "import secrets; print(secrets.token_urlsafe(32))"
        if ($LASTEXITCODE -ne 0) {throw "Could not create a temporary key"}
        Write-Host "Private research key for this session. Do not share or record it."
        Write-Host $env:RIE_TOKEN
    }
    Write-Host "Open http://127.0.0.1:$Port/intelligence"
    & $Python -m project_invest.rie --data $Data --config $Config --port $Port
    if ($LASTEXITCODE -ne 0) {throw "Research gateway stopped with code $LASTEXITCODE"}
} finally {
    $env:RIE_TOKEN = $oldKey
    $env:PYTHONPATH = $oldPath
}
