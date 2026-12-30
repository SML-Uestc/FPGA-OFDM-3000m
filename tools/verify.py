"""Reproducible checks for the repository. No network access unless --loopback is set."""
import argparse
import csv
import hashlib
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PC = ROOT / "PC_Software"
MAT = ROOT / "MATLAB"
TX = ROOT / "FPGA_TX"
RX = ROOT / "FPGA_RX"


def run(*args):
    print(">>", *args, flush=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    env.pop("PYTHONOPTIMIZE", None)
    env.pop("PYTHONPATH", None)
    # Use the active interpreter, including the caller's virtual environment.
    subprocess.run([sys.executable, "-B", *map(str, args)], cwd=PC, env=env, check=True)


def check_of10(src, dest, expected):
    run("cli.py", "--decode", src, "--out", dest)
    report, = dest.glob("*/解调报告.html")
    assert report.stat().st_size > 0
    for name in ("统计.json", "误码率置信上界.csv", "帧图谱.bin"):
        assert report.with_name(name).stat().st_size > 0
    with report.with_name("逐帧统计.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [int(row["Seq"]) for row in rows] == expected
    for row in rows:
        assert row["Accepted"] == row["CRC_OK"] == row["Compared"] == "1"
        assert row["PostBitErrors"] == row["PreBitErrors"] == "0"
        assert row["PrePayloadHex"] == row["PayloadHex"] and len(row["PayloadHex"]) == 128
    evm = sum(float(r["EVMMean_pct"]) for r in rows) / len(rows)
    print("PASS", src.name, expected, "mean EVM %.4f%%" % evm, flush=True)
    return evm


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rtl", action="store_true", help="compare local XSim output with committed fixtures")
    p.add_argument("--loopback", action="store_true", help="also exercise UDP sockets on localhost")
    p.add_argument("--gui", action="store_true", help="also test Tk windows and local GUI capture")
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable assertions with python -O")
    pre = "preamble_data_band_10to99_pre250.txt"
    refs = [(d / pre).read_bytes().split() for d in (TX / "rtl", PC, MAT)]
    assert len(refs[0]) == 250 and refs[0] == refs[1] == refs[2]
    real = ROOT / "Test_Data" / "real_wrap.of10"
    digest = hashlib.sha256(real.read_bytes()).hexdigest()
    assert digest == "c9699da91873779455c012cc9d273f6b144b748b059c6e7d761558cec23e9b30"
    demo = PC / "仿真示例"
    with tempfile.TemporaryDirectory() as t:
        out = Path(t)
        assert math.isclose(check_of10(real, out / "real", [65535, 0, 1]), 1.3036, abs_tol=0.0001)
        assert math.isclose(check_of10(demo / "xsim.of10", out / "sim", [0, 1, 2]), 0.9376, abs_tol=0.0001)
        run("cli.py", demo, "--out", out / "ila")
        detail, = (out / "ila").glob("逐帧统计*.csv")
        with detail.open(encoding="utf-8-sig", newline="") as f:
            assert [r["Seq"] for r in csv.DictReader(f)] == ["6", "1"]
        run("verify_prbs31.py")
        run("verify_comparison.py")
        run("verify_ethernet.py", "--offline")
        if args.rtl:
            traced = TX / "build/sim"
            capture = RX / "build/sim"
            for name in ("da_out_sim_real_ip.txt", "mapper_bits.txt"):
                assert (traced / name).read_bytes().split() == (MAT / name).read_bytes().split(), name
            assert (TX / "build/unit/prbs_expected.mem").read_bytes().split() == (MAT / "prbs_expected.mem").read_bytes().split()
            assert (capture / "dac.txt").read_bytes() == (traced / "da_out_sim_real_ip.txt").read_bytes()
            assert (capture / "xsim.of10").read_bytes() == (demo / "xsim.of10").read_bytes()
            check_of10(capture / "top180.of10", out / "rgmii", [0, 1, 2])
            print("PASS XSim -> DAC -> ADC -> RGMII -> offline decoder")
        if args.loopback:
            run("verify_ethernet.py", "--loopback")
            run("verify_multicast.py")
        if args.gui:
            run("smoke_tk.py")
            run("smoke_ethernet.py")
    print("ALL REQUESTED CHECKS PASSED")


if __name__ == "__main__":
    main()
