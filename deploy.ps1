# PowerShell Launcher for Modular Remote Deployment CLI
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ScriptArgs
)

$ErrorActionPreference = "Stop"

# Use virtualenv python if available, otherwise fallback to system python
$PythonCmd = "python"
if (Test-Path ".venv\Scripts\python.exe") {
    $PythonCmd = ".venv\Scripts\python.exe"
}

& $PythonCmd -m deploy @ScriptArgs
exit $LASTEXITCODE

