# Run in the Vivado 2022.2 PowerShell environment with Python on PATH.
param([string]$DacFile = (Join-Path $PSScriptRoot '../MATLAB/da_out_sim_real_ip.txt'))
$ErrorActionPreference='Stop'
$out=Join-Path $PSScriptRoot 'build/sim'
$rtl=Join-Path $PSScriptRoot 'rtl'
$tests=Join-Path $PSScriptRoot 'sim'
[void][IO.Directory]::CreateDirectory($out)
Copy-Item -LiteralPath $DacFile -Destination (Join-Path $out 'dac.txt') -Force
Push-Location -LiteralPath $out
try {
    $toolDir = Split-Path -Parent (Get-Command xvlog.bat).Source
    $glbl = Join-Path (Split-Path -Parent $toolDir) 'data\verilog\src\glbl.v'
    python -B "$tests/check_stream.py" --prepare
    if($LASTEXITCODE){throw 'Stimulus generation failed'}
    xvlog.bat $glbl
    if($LASTEXITCODE){throw 'glbl compilation failed'}
    xvlog.bat -sv "$rtl/ad_10.sv" "$rtl/adc_stream.sv" "$rtl/udp_sender.sv" "$tests/test_stream.sv" "$tests/test_rgmii.sv"
    if($LASTEXITCODE){throw 'RTL compilation failed'}
    foreach($t in @('stream','rgmii')){
        xelab.bat --timescale 1ns/1ps "test_$t" glbl -L xpm -L unisims_ver -L unimacro_ver -s "sim_$t"
        if($LASTEXITCODE){throw 'Elaboration failed'}
        xsim.bat "sim_$t" -runall
        if($LASTEXITCODE){throw 'Simulation failed'}
        python -B "$tests/check_$t.py"
        if($LASTEXITCODE){throw 'Packet validation failed'}
    }
} finally {
    Pop-Location
}
