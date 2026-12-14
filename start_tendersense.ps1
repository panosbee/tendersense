param(
    [string]$ProjectDir = $PSScriptRoot,
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$OpenPath = "/app",
    [switch]$NoBrowser,
    [switch]$NoMongo,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Write-Step($Message) {
    Write-Host "[TenderSense] $Message" -ForegroundColor Cyan
}

function Write-Ok($Message) {
    Write-Host "[OK] $Message" -ForegroundColor Green
}

function Write-Warn($Message) {
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Test-PortOpen([int]$Port) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = $iar.AsyncWaitHandle.WaitOne(350, $false)
        if ($connected) {
            $client.EndConnect($iar)
        }
        $client.Close()
        return [bool]$connected
    } catch {
        return $false
    }
}

function Wait-HttpOk([string]$Url, [int]$TimeoutSeconds = 45) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 4
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) {
                return $true
            }
        } catch {
            Start-Sleep -Milliseconds 700
        }
    }
    return $false
}

function Start-ManagedProcess([string]$Name, [string]$Command) {
    $logDir = Join-Path $ProjectDir "storage\logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $logPath = Join-Path $logDir "$Name.launch.log"
    $psCommand = "Set-Location `"$ProjectDir`"; `$env:PYTHONIOENCODING='utf-8'; $Command 2>&1 | Tee-Object -FilePath `"$logPath`" -Append"
    if ($DryRun) {
        Write-Host "DRY RUN: powershell -NoExit -NoProfile -Command $psCommand"
        return
    }
    Start-Process powershell -ArgumentList @("-NoExit", "-NoProfile", "-Command", $psCommand) | Out-Null
}

if (-not (Test-Path $ProjectDir)) {
    throw "Project directory not found: $ProjectDir"
}

Set-Location $ProjectDir
$env:PYTHONIOENCODING = "utf-8"

Write-Step "Project: $ProjectDir"

if (-not $NoMongo) {
    Write-Step "Checking MongoDB on port 27017"
    if (Test-PortOpen 27017) {
        Write-Ok "MongoDB is already running"
    } else {
        $mongodPath = "C:\Program Files\MongoDB\Server\8.0\bin\mongod.exe"
        $mongoData = "C:\Users\Panos\mongodata"
        $mongoLog = "C:\Users\Panos\mongodata\mongod.log"
        if (-not (Test-Path $mongodPath)) {
            Write-Warn "mongod.exe not found at $mongodPath. Start MongoDB manually or install MongoDB."
        } else {
            New-Item -ItemType Directory -Force -Path $mongoData | Out-Null
            if ($DryRun) {
                Write-Host "DRY RUN: $mongodPath --dbpath `"$mongoData`" --logpath `"$mongoLog`" --logappend --port 27017"
            } else {
                Start-Process -FilePath $mongodPath -ArgumentList "--dbpath `"$mongoData`" --logpath `"$mongoLog`" --logappend --port 27017" -WindowStyle Hidden | Out-Null
                Start-Sleep -Seconds 2
            }
            if (Test-PortOpen 27017) {
                Write-Ok "MongoDB started"
            } else {
                Write-Warn "MongoDB did not answer on 27017 yet"
            }
        }
    }
}

$backendUrl = "http://127.0.0.1:$BackendPort"
$frontendUrl = "http://127.0.0.1:$FrontendPort"

Write-Step "Checking backend $backendUrl"
if (Test-PortOpen $BackendPort) {
    Write-Ok "Backend port $BackendPort is already in use; assuming TenderSense backend is running"
} else {
    Start-ManagedProcess "backend" "python -m uvicorn backend.main:app --host 0.0.0.0 --port $BackendPort"
    if ($DryRun) {
        Write-Ok "Dry run: backend command validated"
    } elseif (Wait-HttpOk "$backendUrl/api/health" 60) {
        Write-Ok "Backend is ready at $backendUrl"
    } else {
        Write-Warn "Backend did not become ready in time. Check storage\logs\backend.launch.log"
    }
}

Write-Step "Checking frontend $frontendUrl"
if (Test-PortOpen $FrontendPort) {
    Write-Ok "Frontend port $FrontendPort is already in use; assuming TenderSense frontend is running"
} else {
    # Το TENDERSENSE_BACKEND_URL περνάει μέσω του parent environment —
    # πιο αξιόπιστο από inline env assignment μέσα στο child command.
    $env:TENDERSENSE_BACKEND_URL = $backendUrl
    $frontendCommand = "python -m uvicorn frontend_server:app --host 127.0.0.1 --port $FrontendPort"
    Start-ManagedProcess "frontend" $frontendCommand
    if ($DryRun) {
        Write-Ok "Dry run: frontend command validated"
    } elseif (Wait-HttpOk $frontendUrl 45) {
        Write-Ok "Frontend is ready at $frontendUrl"
    } else {
        Write-Warn "Frontend did not become ready in time. Check storage\logs\frontend.launch.log"
    }
}

$targetUrl = "$frontendUrl$OpenPath"
if (-not $NoBrowser) {
    Write-Step "Opening $targetUrl"
    if (-not $DryRun) {
        Start-Process $targetUrl | Out-Null
    }
}

Write-Host ""
Write-Ok "TenderSense launcher finished"
Write-Host "Backend:  $backendUrl" -ForegroundColor White
Write-Host "Frontend: $frontendUrl" -ForegroundColor White
Write-Host "Main app: $targetUrl" -ForegroundColor White
