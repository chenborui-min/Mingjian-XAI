$ErrorActionPreference = 'Stop'
$ProjectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
& (Join-Path $ProjectRoot '../.venv\Scripts\python.exe') (Join-Path $ProjectRoot 'scripts\manage.py') start
if ($LASTEXITCODE -ne 0) { throw 'Start failed; inspect project logs' }
