param([switch]$Run, [string]$Backend="auto")
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
foreach ($item in @(@('python','Python.Python.3.13'),@('git','Git.Git'),@('npm.cmd','OpenJS.NodeJS.LTS'))) {
    if (-not (Get-Command $item[0] -ErrorAction SilentlyContinue)) {
        winget install --id $item[1] --exact --silent --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) { throw "Installation failed for $($item[1])" }
        $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine')+';'+[Environment]::GetEnvironmentVariable('Path','User')+';'+$env:Path
    }
}
python install.py --backend $Backend
if ($LASTEXITCODE -ne 0) { throw 'SwarmDesk setup failed' }
if ($Run) { & "$PSScriptRoot\.venv\Scripts\python.exe" -m swarm }
