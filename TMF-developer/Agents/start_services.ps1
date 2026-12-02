# Starts the MCP server and the three agents in four separate PowerShell
# windows, each running inside the Agents\.venv virtual environment.
# Run from the Agents/ folder.

$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$venvPy = Join-Path $here ".venv\Scripts\python.exe"

if (-not (Test-Path $venvPy)) {
    Write-Host "ERROR: venv not found at $venvPy" -ForegroundColor Red
    Write-Host "Create it first:  python -m venv .venv" -ForegroundColor Yellow
    exit 1
}

# Load .env into the parent shell so child processes inherit ANTHROPIC_API_KEY
$envFile = Join-Path $here ".env"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        if ($_ -match '^\s*([^#=\s]+)\s*=\s*(.*)\s*$') {
            Set-Item -Path "env:$($matches[1])" -Value $matches[2]
        }
    }
    Write-Host "Loaded environment from $envFile" -ForegroundColor Green
} else {
    Write-Host "WARNING: $envFile not found - agents will fail without ANTHROPIC_API_KEY" -ForegroundColor Yellow
}

function Start-Window($title, $module) {
    Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "Set-Location -Path '$here'; " +
        "`$Host.UI.RawUI.WindowTitle = '$title'; " +
        "& '$venvPy' -m $module"
    )
}

Start-Window "MCP Server"        "mcp_server.server"
Start-Sleep -Seconds 2
Start-Window "RCA Agent"         "rca_agent.agent"
Start-Window "Remediation Agent" "remediation_agent.agent"
Start-Window "Triaging Agent"    "triaging_agent.agent"

Write-Host ""
Write-Host "All services starting (using $venvPy)." -ForegroundColor Green
Write-Host "Wait ~5 seconds, then run the demo with the venv python:" -ForegroundColor Green
Write-Host "  .\.venv\Scripts\python.exe run_demo.py" -ForegroundColor Green
