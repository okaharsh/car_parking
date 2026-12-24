# SANJAYA Foreground Competition Demo Launcher
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$PyExe = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $PyExe)) {
    throw "Virtual environment Python not found at $PyExe"
}

$ForwardArgs = New-Object System.Collections.Generic.List[string]
$i = 0
while ($i -lt $args.Count) {
    $arg = [string]$args[$i]
    switch -Wildcard ($arg) {
        "--host" {
            if ($i + 1 -ge $args.Count) {
                throw "Missing value for --host"
            }
            $ForwardArgs.Add("--host")
            $ForwardArgs.Add([string]$args[$i + 1])
            $i += 2
            break
        }
        "--host=*" {
            $ForwardArgs.Add($arg)
            $i += 1
            break
        }
        "--port" {
            if ($i + 1 -ge $args.Count) {
                throw "Missing value for --port"
            }
            $ForwardArgs.Add("--port")
            $ForwardArgs.Add([string]$args[$i + 1])
            $i += 2
            break
        }
        "--port=*" {
            $ForwardArgs.Add($arg)
            $i += 1
            break
        }
        "--open" {
            $ForwardArgs.Add("--open")
            $i += 1
            break
        }
        "--skip-check" {
            $ForwardArgs.Add("--skip-check")
            $i += 1
            break
        }
        "--check-only" {
            $ForwardArgs.Add("--check-only")
            $i += 1
            break
        }
        "--json-check" {
            $ForwardArgs.Add("--json-check")
            $i += 1
            break
        }
        "-h" {
            $ForwardArgs.Add("--help")
            $i += 1
            break
        }
        "--help" {
            $ForwardArgs.Add("--help")
            $i += 1
            break
        }
        default {
            throw "Unknown option: $arg"
        }
    }
}

$StartScript = Join-Path $PSScriptRoot "start_sanjaya.py"
& $PyExe $StartScript @ForwardArgs
exit $LASTEXITCODE
