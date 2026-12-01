# Starts the three services needed to exercise the triaging agent's
# existing-execution / supervisor-trigger flow, each in its own PowerShell
# window using the Agents\.venv interpreter:
#
#   1. MCP Server      (mcp_server.server)                       :8800
#   2. Triaging Agent  (new-triaging-agent_latest\triaging_agent.agent) :8086
#   3. Status Service  (status_service\main.py)                  :8089
#
# The triaging agent lives in Agents\new-triaging-agent_latest and does NOT
# carry its own copy of `shared` or the A2A-T package, so it is launched from
# that folder with PYTHONPATH pointing back at Agents (for `shared`) and the
# A2A-T source tree (for `a2a_telecom`).
#
# Run from the Agents/ folder:  .\start_triage_demo.ps1

$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$venvPy = Join-Path $here ".venv\Scripts\python.exe"
$statusDir = Join-Path (Split-Path -Parent $here) "status_service"
$triageDir = Join-Path $here "new-triaging-agent_latest"
$a2atPy = Join-Path (Split-Path -Parent $here) "A2A-T\src\python"

if (-not (Test-Path $venvPy)) {
    Write-Host "ERROR: venv not found at $venvPy" -ForegroundColor Red
    Write-Host "Create it first:  python -m venv .venv" -ForegroundColor Yellow
    exit 1
}

# Load a .env file into this shell so child windows inherit the values.
function Import-DotEnv($path) {
    if (Test-Path $path) {
        Get-Content $path | ForEach-Object {
            if ($_ -match '^\s*([^#=\s]+)\s*=\s*(.*)\s*$') {
                Set-Item -Path "env:$($matches[1])" -Value $matches[2]
            }
        }
        Write-Host "Loaded environment from $path" -ForegroundColor Green
    }
}

# Agents\.env first (ANTHROPIC_API_KEY, OPENSEARCH_*, ...), then the triaging
# agent's own .env on top so its OBSERVABILITY_API_URL / GATEWAY_INVOKE_URL /
# SUPERVISOR_AGENT_NAME win for the triaging window. These keys are ignored by
# the MCP server and status service, so loading them globally is harmless.
Import-DotEnv (Join-Path $here ".env")
Import-DotEnv (Join-Path $triageDir ".env")

# Start a module (-m) from the Agents folder in its own window.
function Start-Module($title, $module) {
    Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "Set-Location -Path '$here'; " +
        "`$Host.UI.RawUI.WindowTitle = '$title'; " +
        "& '$venvPy' -m $module"
    )
}

# Start a script from an arbitrary working directory in its own window.
function Start-Script($title, $workdir, $script) {
    Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "Set-Location -Path '$workdir'; " +
        "`$Host.UI.RawUI.WindowTitle = '$title'; " +
        "& '$venvPy' $script"
    )
}

# Start the relocated triaging agent: cwd = new-triaging-agent (so its own
# `triaging_agent` package wins), PYTHONPATH adds Agents (for `shared`) and the
# A2A-T source tree (for `a2a_telecom`).
function Start-Triaging($title) {
    Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "Set-Location -Path '$triageDir'; " +
        "`$Host.UI.RawUI.WindowTitle = '$title'; " +
        "`$env:PYTHONPATH = '$here;$a2atPy'; " +
        "& '$venvPy' -m triaging_agent.agent"
    )
}

Start-Module "MCP Server" "mcp_server.server"
Start-Sleep -Seconds 2

if (Test-Path (Join-Path $triageDir "triaging_agent\agent.py")) {
    Start-Triaging "Triaging Agent"
} else {
    Write-Host "WARNING: triaging agent not found at $triageDir - skipping" -ForegroundColor Yellow
}

if (Test-Path (Join-Path $statusDir "main.py")) {
    Start-Script "Status Service" $statusDir "main.py"
} else {
    Write-Host "WARNING: status_service\main.py not found at $statusDir - skipping" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Started MCP (:8800), Triaging Agent (:8086), Status Service (:8089)." -ForegroundColor Green
Write-Host "Wait ~5 seconds, then send a complaint to the triaging agent:" -ForegroundColor Green
Write-Host "  curl.exe -N -X POST http://127.0.0.1:8086/a2a -H 'Content-Type: application/json' --data-binary '@test_request.json'" -ForegroundColor Green
Write-Host "  # or:  & '$venvPy' test_a2a_sse.py" -ForegroundColor Green
