# Optional Windows builds. Run inside an environment with PyInstaller.
$ErrorActionPreference = 'Stop'
$pc = Join-Path $PSScriptRoot '../PC_Software'
Push-Location -LiteralPath $pc
try {
    foreach ($tool in @('ofdm_cli', 'ofdm_gui')) {
        & python -m PyInstaller --noconfirm --workpath build --distpath dist "$tool.spec"
        if ($LASTEXITCODE -or !(Test-Path -LiteralPath "dist/$tool.exe")) {
            throw "Build failed for $tool"
        }
    }
    $example = [IO.Path]::Combine($pc, '仿真示例')
    Copy-Item -LiteralPath $example -Destination 'dist' -Recurse -Force
    Copy-Item -LiteralPath '操作说明.md' -Destination 'dist' -Force
    Copy-Item -LiteralPath 'preamble_data_band_10to99_pre250.txt' -Destination 'dist' -Force
    Write-Output "Windows apps are ready in PC_Software/dist."
} finally {
    Pop-Location
}
