# Builds the standalone Linux packages in Docker (Docker Desktop must be running). From anywhere:
#     packaging\linux\build.ps1                          -> dist-linux\bootagents-linux-x86_64.tar.gz
#     packaging\linux\build.ps1 -Platform linux/arm64    -> dist-linux\bootagents-linux-aarch64.tar.gz (runs under emulation: slow)
# The build also unpacks the result in a clean image and runs it (packaging/linux/smoke.sh); if that fails, so does this.
param(
    [string]$Platform = "linux/amd64",
    [string]$Python = "3.13"
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$out = Join-Path $root "dist-linux"

docker build --platform $Platform --build-arg "PYTHON=$Python" --target out --output "type=local,dest=$out" `
    -f (Join-Path $root "packaging\linux\Dockerfile") $root
if ($LASTEXITCODE -ne 0) { throw "docker build failed (is Docker Desktop running?)" }

Get-ChildItem $out | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
