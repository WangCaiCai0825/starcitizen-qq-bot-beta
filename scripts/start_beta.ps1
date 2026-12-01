$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $project '.venv\Scripts\python.exe'
Set-Location -LiteralPath $project
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create .venv and install the dependencies as described in README.md.'
}
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
if (-not $env:NO_PROXY) { $env:NO_PROXY = '*' }
& $python -B (Join-Path $project 'bot.py')
exit $LASTEXITCODE
