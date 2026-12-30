# Run in a Vivado 2022.2 PowerShell environment after generating the IP.
$ErrorActionPreference = 'Stop'
$project = Join-Path $PSScriptRoot 'build/ofdm-v6-2'
$ip = Join-Path $project 'ofdm-v6.gen/sources_1/ip'
$src = Join-Path $PSScriptRoot 'rtl'
$tests = Join-Path $PSScriptRoot 'sim'
$tb = Join-Path $tests 'top_tb.v'
$sim = Join-Path $PSScriptRoot 'build/sim'
if (!(Test-Path -LiteralPath "$ip/IFFT/sim/IFFT.vhd")) {
    throw 'First run vivado -mode batch -source FPGA_TX/create.tcl'
}
[void][IO.Directory]::CreateDirectory($sim)
$vivado = Split-Path (Split-Path (Get-Command xvlog.bat).Source)
Push-Location -LiteralPath $sim
try {
    Copy-Item -LiteralPath "$ip/Frame_RAM/Frame_RAM.mif","$src/preamble_data_band_10to99_pre250.txt" -Destination $sim -Force
    $rtl = (Get-ChildItem "$src/*.v").FullName
    & xvlog.bat --relax --work xil_defaultlib "$ip/ila_0/sim/ila_0.v" "$ip/Frame_RAM/sim/Frame_RAM.v" "$ip/fifo_generator_0/sim/fifo_generator_0.v" @rtl $tb "$vivado/data/verilog/src/glbl.v" -log tx_xvlog.log
    if ($LASTEXITCODE) {throw 'xvlog failed'}
    & xvhdl.bat --relax --work xil_defaultlib "$ip/IFFT/sim/IFFT.vhd" -log tx_xvhdl.log
    if ($LASTEXITCODE) {throw 'xvhdl failed'}
    & xelab.bat --relax --mt 2 -L xil_defaultlib -L fifo_generator_v13_2_7 -L xbip_utils_v3_0_10 -L axi_utils_v2_0_6 -L c_reg_fd_v12_0_6 -L xbip_dsp48_wrapper_v3_0_4 -L xbip_pipe_v3_0_6 -L xbip_dsp48_addsub_v3_0_6 -L xbip_addsub_v3_0_6 -L c_addsub_v12_0_14 -L c_mux_bit_v12_0_6 -L c_shift_ram_v12_0_14 -L xbip_bram18k_v3_0_6 -L mult_gen_v12_0_18 -L cmpy_v6_0_21 -L floating_point_v7_0_20 -L xfft_v9_1_8 -L blk_mem_gen_v8_4_5 -L unisims_ver -L unimacro_ver -L secureip -L xpm --snapshot tx_test xil_defaultlib.top_tb xil_defaultlib.glbl -log tx_elab.log
    if ($LASTEXITCODE) {throw 'xelab failed'}
    & xsim.bat tx_test -runall -log tx_xsim.log
    if ($LASTEXITCODE -or !(Select-String -Path tx_xsim.log -Pattern 'TX_PASS Ns=2')) {throw 'XSim failed'}
    & python -B "$tests/check_dac.py"
    if ($LASTEXITCODE) {throw 'DAC decode failed'}
} finally { Pop-Location }