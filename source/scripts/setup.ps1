param([switch]$WithModels, [string]$IndexUrl = 'https://pypi.org/simple', [string]$PythonPath = '')
$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Push-Location -LiteralPath $ProjectRoot
try {
    $env:PIP_CACHE_DIR = Join-Path $ProjectRoot '.cache\pip'
    $env:npm_config_cache = Join-Path $ProjectRoot '.cache\npm'
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $ProjectRoot '.cache\ms-playwright'
    $env:TEMP = Join-Path $ProjectRoot '.cache\tmp'
    $env:TMP = $env:TEMP
    $env:MLFLOW_DISABLE_AGENT_HINT = '1'
    New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
    $ProjectPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $ProjectPython)) {
        if ($PythonPath) { & $PythonPath -m venv .venv }
        elseif (Get-Command py -ErrorAction SilentlyContinue) { & py -3.12 -m venv .venv }
        else { & python -m venv .venv }
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 venv creation failed; supply -PythonPath to a local Python 3.12 executable' }
    }
    & $ProjectPython -c 'import sys; assert sys.version_info[:2] == (3, 12), "This lock file requires Python 3.12"'
    if ($LASTEXITCODE -ne 0) { throw 'Use a Python 3.12 local virtual environment' }
    if (Test-Path -LiteralPath 'requirements-lock.txt') {
        & $ProjectPython -m pip install -r requirements-lock.txt --index-url $IndexUrl
        if ($LASTEXITCODE -ne 0) { throw 'Locked dependency install failed' }
        & $ProjectPython -m pip install -e '.[dev]' --no-deps
    } else { & $ProjectPython -m pip install -e '.[dev]' --index-url $IndexUrl }
    if ($LASTEXITCODE -ne 0) { throw 'Project dependency install failed' }
    Push-Location -LiteralPath (Join-Path $ProjectRoot 'frontend')
    try { & npm.cmd ci --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }; & npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' } } finally { Pop-Location }
    & $ProjectPython -m mingjian.cli init
    if ($WithModels) { & $ProjectPython -m mingjian.cli bootstrap; if ($LASTEXITCODE -ne 0) { throw 'Model bootstrap failed; completed model versions were retained' } }
    Write-Host 'Local setup ready. Use scripts/start.ps1. Credentials are in .runtime/credentials.json.'
} finally { Pop-Location }
