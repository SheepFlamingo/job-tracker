# One-command setup & launcher for Windows (PowerShell)
# Usage: .\start.ps1
$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

function Resolve-DockerExe {
    $cmd = Get-Command docker -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin\docker.exe"),
        "C:\Program Files\Docker\Docker\resources\bin\docker.exe"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    throw "Docker CLI not found. Please install and start Docker Desktop (https://www.docker.com/products/docker-desktop/), then re-run .\start.ps1."
}

function Set-EnvValue {
    param([string]$Path, [string]$Key, [string]$Value)
    $fullPath = if ([System.IO.Path]::IsPathRooted($Path)) { $Path } else { Join-Path (Get-Location).Path $Path }
    $lines = if (Test-Path $fullPath) { [System.IO.File]::ReadAllLines($fullPath) } else { @() }
    $found = $false
    $updated = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        if ($line -match "^\s*#?\s*$([regex]::Escape($Key))=") {
            if (-not $found) {
                $found = $true
                $updated.Add("$Key=$Value")
            }
        } else {
            $updated.Add($line)
        }
    }
    if (-not $found) { $updated.Add("$Key=$Value") }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($fullPath, $updated.ToArray(), $utf8NoBom)
}

$dockerExe = Resolve-DockerExe
$dockerBinDir = Split-Path -Path $dockerExe -Parent
if ($dockerBinDir -and ($env:PATH -notlike "*$dockerBinDir*")) {
    $env:PATH = "$dockerBinDir;$env:PATH"
}
$profile = ""

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host ""
    Write-Host "=== JobTrack First-Time Setup ===" -ForegroundColor Cyan
    Write-Host "Choose how you want to run the AI job scorer (see docs/MODELS.md for hardware details):"
    Write-Host "  1) Local NVIDIA GPU - 8 GB+ VRAM (e.g. RTX 3080/4060/4070) -> qwen3:8b  (`$0 tokens)"
    Write-Host "  2) Local NVIDIA GPU - 4-6 GB VRAM (e.g. RTX 3050/2060)     -> qwen3:4b  (`$0 tokens)"
    Write-Host "  3) Budget AMD GPU (e.g. RX 570 4/8 GB) via native Vulkan Ollama (see docs/MODELS.md, `$0)"
    Write-Host "  4) CPU-only laptop/PC (No GPU, 8-16 GB RAM)                -> qwen2.5:3b (`$0 tokens)"
    Write-Host "  5) Cloud API - OpenAI (gpt-4o-mini, requires OPENAI_API_KEY)"
    Write-Host "  6) Cloud API - Google Gemini (gemini-helium, requires GEMINI_API_KEY)"
    $choice = Read-Host "Enter choice [1-6] (default: 4)"
    if (-not $choice) { $choice = "4" }

    switch ($choice.Trim()) {
        "1" {
            Set-EnvValue ".env" "LLM_PROVIDER" "ollama"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "qwen3:8b"
            Set-EnvValue ".env" "LOCAL_LLM_CTX" "16384"
            $profile = "local-gpu"
        }
        "2" {
            Set-EnvValue ".env" "LLM_PROVIDER" "ollama"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "qwen3:4b"
            Set-EnvValue ".env" "LOCAL_LLM_CTX" "16384"
            $profile = "local-gpu"
        }
        "3" {
            Set-EnvValue ".env" "LLM_PROVIDER" "ollama"
            Set-EnvValue ".env" "LOCAL_LLM_URL" "http://host.docker.internal:11434"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "qwen3:1.7b"
            Set-EnvValue ".env" "LOCAL_LLM_CTX" "8192"
            Write-Host "Tip: Start native Windows Ollama with OLLAMA_VULKAN=1 and run: ollama pull qwen3:1.7b (4 GB RX 570) or qwen3:4b (8 GB RX 570 — update LOCAL_LLM_MODEL in .env). See docs/MODELS.md." -ForegroundColor Yellow
        }
        "4" {
            Set-EnvValue ".env" "LLM_PROVIDER" "ollama"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "qwen2.5:3b"
            Set-EnvValue ".env" "LOCAL_LLM_CTX" "12288"
            $profile = "local-cpu"
        }
        "5" {
            $key = Read-Host "Paste your OPENAI_API_KEY"
            Set-EnvValue ".env" "LLM_PROVIDER" "openai"
            Set-EnvValue ".env" "OPENAI_API_KEY" $key.Trim()
            Set-EnvValue ".env" "LOCAL_LLM_URL" "https://api.openai.com/v1"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "gpt-4o-mini"
        }
        "6" {
            $key = Read-Host "Paste your GEMINI_API_KEY"
            Set-EnvValue ".env" "LLM_PROVIDER" "gemini"
            Set-EnvValue ".env" "GEMINI_API_KEY" $key.Trim()
        }
        default {
            Write-Host "Unknown option; defaulting to CPU-only Ollama (qwen2.5:3b)." -ForegroundColor Yellow
            Set-EnvValue ".env" "LLM_PROVIDER" "ollama"
            Set-EnvValue ".env" "LOCAL_LLM_MODEL" "qwen2.5:3b"
            Set-EnvValue ".env" "LOCAL_LLM_CTX" "12288"
            $profile = "local-cpu"
        }
    }
    Set-EnvValue ".env" "COMPOSE_PROFILE_HINT" $profile
} else {
    $hintLine = (Get-Content ".env" | Where-Object { $_ -match "^\s*COMPOSE_PROFILE_HINT=" } | Select-Object -First 1)
    if ($hintLine) {
        $profile = ($hintLine -split "=", 2)[1].Trim()
    }
}

Write-Host ""
if ($profile) {
    Write-Host "Starting JobTrack with Docker Compose profile '$profile'..." -ForegroundColor Green
    & $dockerExe compose --profile $profile up -d --build
} else {
    Write-Host "Starting JobTrack..." -ForegroundColor Green
    & $dockerExe compose up -d --build
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "JobTrack is starting at http://localhost:8000" -ForegroundColor Cyan
Write-Host "1) Open http://localhost:8000 -> Settings & Resume"
Write-Host "2) Upload your resume (.pdf/.md) and add your Target Roles"
Write-Host "3) Click 'Run Scrape' in the top bar!"
