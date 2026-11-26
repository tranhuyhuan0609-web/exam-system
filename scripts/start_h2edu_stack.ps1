$ErrorActionPreference = "Continue"

$RepoRoot = "C:\Gitrepos\exam-gemini"
$PywExe = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $PywExe)) {
    $PywExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
$LogDir = Join-Path $RepoRoot "logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$StackLog = Join-Path $LogDir "stack_autostart.log"

function Write-StackLog([string]$Message) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $StackLog -Value "[$ts] $Message" -Encoding UTF8
}

function Test-TcpPort([string]$HostName, [int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(800, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($iar) | Out-Null
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-PyModuleRunning([string]$Needle) {
    $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine.Contains($Needle)) {
            return $true
        }
    }
    return $false
}

function Start-Detached([string]$CommandLine, [string]$WorkDir) {
    $res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $CommandLine
        CurrentDirectory = $WorkDir
    }
    return $res.ReturnValue
}

Write-StackLog "=== H2Edu Stack AutoStart Triggered ==="

# 1. Wait up to 10 minutes for Docker daemon & PostgreSQL (port 5432).
# If Docker is running but exam-gemini containers are stopped, start core infra containers.
$deadline = (Get-Date).AddMinutes(10)
$dockerBroughtUp = $false
while ((Get-Date) -lt $deadline) {
    if (-not $dockerBroughtUp) {
        try {
            $null = & docker info 2>$null
            if ($LASTEXITCODE -eq 0) {
                if (-not (Test-TcpPort "127.0.0.1" 5432)) {
                    Write-StackLog "Docker ready, starting exam-gemini core infra (db, redis, s3, vault)..."
                    Push-Location $RepoRoot
                    & docker compose up -d db redis s3 vault 2>&1 | Out-Null
                    Pop-Location
                }
                if (-not (Test-TcpPort "127.0.0.1" 9092)) {
                    Write-StackLog "Port 9092 not open yet, starting redpanda..."
                    Push-Location $RepoRoot
                    & docker compose up -d redpanda 2>&1 | Out-Null
                    Pop-Location
                }
                $dockerBroughtUp = $true
            }
        } catch {}
    }

    if ((Test-TcpPort "127.0.0.1" 5432) -and (Test-TcpPort "127.0.0.1" 9092)) {
        break
    }
    Start-Sleep -Seconds 5
}

if (-not (Test-TcpPort "127.0.0.1" 5432)) {
    Write-StackLog "TIMEOUT: PostgreSQL (127.0.0.1:5432) did not become ready within 10 minutes. Exiting."
    exit 1
}

$Ipv4Patch = "import os, sys, socket; _g=socket.getaddrinfo; socket.getaddrinfo=lambda h,p,f=0,t=0,pr=0,fl=0: _g('127.0.0.1' if h=='localhost' else h,p,socket.AF_INET if h=='localhost' else f,t,pr,fl);"

# 2. Backend FastAPI (:8000)
if (-not (Test-TcpPort "127.0.0.1" 8000)) {
    $beLog = Join-Path $LogDir "backend.log"
    $cmd = "`"$PywExe`" -c `"$Ipv4Patch sys.stdout=open(r'$beLog','a',encoding='utf-8',buffering=1); sys.stderr=sys.stdout; import uvicorn; uvicorn.run('app.main:app', host='127.0.0.1', port=8000)`""
    $rc = Start-Detached $cmd $RepoRoot
    Write-StackLog "Started Backend (:8000) rc=$rc"
} else {
    Write-StackLog "Backend (:8000) already running"
}

# 3. Frontend Next.js (:3000)
if (-not (Test-TcpPort "127.0.0.1" 3000)) {
    $feDir = Join-Path $RepoRoot "frontend"
    $feLog = Join-Path $LogDir "frontend.log"
    $cmd = "cmd.exe /d /c npm run dev -- --port 3000 >> `"$feLog`" 2>&1"
    $rc = Start-Detached $cmd $feDir
    Write-StackLog "Started Frontend (:3000) rc=$rc"
} else {
    Write-StackLog "Frontend (:3000) already running"
}

# 4. Worker (outbox relay + grading + crawl)
if (-not (Test-PyModuleRunning "app.worker")) {
    $wkLog = Join-Path $LogDir "worker.log"
    $cmd = "`"$PywExe`" -c `"$Ipv4Patch os.environ['KAFKA_BOOTSTRAP_SERVERS']='127.0.0.1:9092'; sys.stdout=open(r'$wkLog','a',encoding='utf-8',buffering=1); sys.stderr=sys.stdout; from app.worker import main; main()`""
    $rc = Start-Detached $cmd $RepoRoot
    Write-StackLog "Started app.worker rc=$rc"
} else {
    Write-StackLog "app.worker already running"
}

# 5. Flow 2 Repairer
if (-not (Test-PyModuleRunning "app.question_repairer")) {
    $rpLog = Join-Path $LogDir "repairer.log"
    $cmd = "`"$PywExe`" -c `"$Ipv4Patch os.environ['KAFKA_BOOTSTRAP_SERVERS']='127.0.0.1:9092'; sys.stdout=open(r'$rpLog','a',encoding='utf-8',buffering=1); sys.stderr=sys.stdout; from app.question_repairer import main; main()`""
    $rc = Start-Detached $cmd $RepoRoot
    Write-StackLog "Started app.question_repairer rc=$rc"
} else {
    Write-StackLog "app.question_repairer already running"
}

# 6. Flow 3 Gatekeeper
if (-not (Test-PyModuleRunning "app.question_gatekeeper")) {
    $gkLog = Join-Path $LogDir "gatekeeper.log"
    $cmd = "`"$PywExe`" -c `"$Ipv4Patch os.environ['KAFKA_BOOTSTRAP_SERVERS']='127.0.0.1:9092'; os.environ.setdefault('GATEKEEPER_ACTOR_ID','01a1df80-8cec-70cb-9590-b7b1ad435674'); sys.stdout=open(r'$gkLog','a',encoding='utf-8',buffering=1); sys.stderr=sys.stdout; from app.question_gatekeeper import main; main()`""
    $rc = Start-Detached $cmd $RepoRoot
    Write-StackLog "Started app.question_gatekeeper rc=$rc"
} else {
    Write-StackLog "app.question_gatekeeper already running"
}

Write-StackLog "=== H2Edu Stack Check Complete ==="
exit 0

