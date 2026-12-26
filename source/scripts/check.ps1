$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Push-Location -LiteralPath $ProjectRoot
try {
    $PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    $env:MPLCONFIGDIR = Join-Path $ProjectRoot '.cache\matplotlib'
    $env:MLFLOW_DISABLE_AGENT_HINT = '1'
    New-Item -ItemType Directory -Force -Path '.runtime/verification' | Out-Null
    New-Item -ItemType Directory -Force -Path '.runtime/pytest-runs' | Out-Null
    & $PythonExe -m ruff check backend scripts
    if ($LASTEXITCODE -ne 0) { throw 'Python lint failed' }
    $TestRun = Join-Path '.runtime/pytest-runs' ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    & $PythonExe -m pytest "--basetemp=$TestRun" --cov=mingjian --cov-report=term-missing --cov-report=html:.runtime/coverage --cov-report=json:.runtime/verification/coverage.json --junitxml=.runtime/verification/backend-junit.xml
    if ($LASTEXITCODE -ne 0) { throw 'Backend verification failed' }
    Push-Location -LiteralPath (Join-Path $ProjectRoot 'frontend')
    try { & npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }; & npm.cmd exec -- prettier --check src; if ($LASTEXITCODE -ne 0) { throw 'Frontend formatting failed' } } finally { Pop-Location }
} finally { Pop-Location }
