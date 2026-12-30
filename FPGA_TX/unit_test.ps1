# Unit tests use RTL only. No generated IP needed.
$ErrorActionPreference='Stop'
$tests=Join-Path $PSScriptRoot 'sim'
$rtl=Join-Path $PSScriptRoot 'rtl'
$out=Join-Path $PSScriptRoot 'build/unit'
[void][IO.Directory]::CreateDirectory($out)
Push-Location -LiteralPath $out
try {
    & python -B "$tests/vectors.py"
    if ($LASTEXITCODE) {throw 'vectors failed'}
    & python -B "$tests/wrap_vectors.py"
    if ($LASTEXITCODE) {throw 'wrap vectors failed'}
    & xvlog.bat "$rtl/data_gen.v" "$rtl/tx_frame_encoder.v" "$tests/encoder_tb.v" "$tests/prbs_wrap_tb.v"
    if ($LASTEXITCODE) {throw 'compile failed'}
    foreach ($case in @('encoder','prbs_wrap')) {
        & xelab.bat "work.$($case)_tb" -s "test_$case"
        if ($LASTEXITCODE) {throw 'elaboration failed'}
        & xsim.bat "test_$case" -runall -log "$case.log"
        if ($LASTEXITCODE -or !(Select-String -LiteralPath "$case.log" -SimpleMatch "$($case.ToUpper())_PASS")) {
            throw "Failed simulation $case"
        }
    }
} finally { Pop-Location }
