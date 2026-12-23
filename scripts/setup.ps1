param(
    [string]$Proxy,
    [switch]$CpuOnly,
    [int]$Workers = 8
)
$ErrorActionPreference = 'Stop'
$previous = $env:HTTPS_PROXY
Push-Location (Split-Path $PSScriptRoot)
function Invoke-AssistantPython {
    & python -B @args
    if ($LASTEXITCODE -ne 0) { throw "Python exited with code $LASTEXITCODE" }
}
try {
    if ($Proxy) { $env:HTTPS_PROXY = $Proxy }
    Invoke-AssistantPython -c 'import sys; assert sys.version_info[:2] == (3,13), "Use Python 3.13 x64"'
    if (!(Test-Path .runtime\lib\faster_whisper)) {
        Invoke-AssistantPython -m pip install --target .runtime\lib --no-compile --only-binary=:all: -r requirements.txt
    }
    if (!(Test-Path .runtime\capture\capture_system_or_process_audio)) {
        Invoke-AssistantPython -m pip install --target .runtime\capture --no-compile --only-binary=:all: capture-system-or-process-audio==1.4.2
    }
    if (!(Test-Path .runtime\qt\PySide6)) {
        Invoke-AssistantPython -m pip install --target .runtime\qt --no-compile --only-binary=:all: PySide6-Essentials==6.9.3
    }
    if (!(Test-Path .runtime\speech\piper_tts) -or !(Test-Path .runtime\speech\comtypes) -or !(Test-Path .runtime\speech\pathvalidate)) {
        Invoke-AssistantPython -m pip install --target .runtime\speech --no-compile --no-deps --only-binary=:all: piper-tts==1.9.2 comtypes==1.4.13 pathvalidate==3.3.1
    }
    Invoke-AssistantPython scripts\dictionary_setup.py
    Invoke-AssistantPython scripts\fetch.py base.en small.en jfk piper --workers $Workers
    if (!$CpuOnly -and !(Test-Path .runtime\gpu\nvidia\cublas\bin\cublas64_12.dll)) {
        Invoke-AssistantPython scripts\fetch.py cublas --workers $Workers
        $wheel = Get-Item .runtime\wheels\nvidia_cublas_cu12-12.6.4.1-py3-none-win_amd64.whl
        Invoke-AssistantPython -m pip install --no-index --target .runtime\gpu --no-compile --no-deps $wheel.FullName
    }
    & .\scripts\samples.ps1
} finally {
    $env:HTTPS_PROXY = $previous
    Pop-Location
}
