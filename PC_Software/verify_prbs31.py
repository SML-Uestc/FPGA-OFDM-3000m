"""Regression test with the FPGA and MATLAB PRBS31 test vectors. Run with the MATLAB directory as argument."""
from pathlib import Path
import sys
import numpy as np
import tempfile
import csv
import engine

PREFIX = "1M512_3000m_12_23_PRBS31_"


def write_capture(folder, group, frames):
    path = Path(folder) / (PREFIX + str(group) + ".csv")
    data = np.repeat(512 + 3 * (frames.ravel() - 128), 50)
    adc = np.r_[np.full(1537, 512), data, np.full(51985, 512)]
    with path.open("w", newline="", encoding="ascii") as f:
        f.write("Sample in Buffer,Sample in Window,TRIGGER,ad_otr_2_IBUF,ad_data_2_IBUF[9:0]\n")
        f.write("Radix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,UNSIGNED\n")
        f.writelines("%d,%d,%d,0,%d\n" % (i, i, int(i == 0), x) for i, x in enumerate(adc))
    return str(path)


def read_bits(path):
    return np.array([[int(c) for c in s] for s in path.read_text().splitlines()], np.uint8)


def labels(bits):
    return bits.reshape(-1, 82, 4) @ np.array([8, 4, 2, 1])


def damaged_wave(dac, mapper):
    w = dac[:2].copy()
    b = mapper[:2].copy()
    b[0, [453, 649]] ^= 1
    b[1, [15, 223]] ^= 1
    pilots = [10, 19, 28, 45, 63, 80, 98]
    data = [i for i in range(10, 99) if i not in pilots]
    levels = np.array([-61, -20, 61, 20])
    for j, q in enumerate(labels(b)):
        X = np.zeros(257, dtype=complex)
        X[pilots] = 127 + 127j
        X[data] = levels[q // 4] + 1j * levels[q % 4]
        y = np.fft.irfft(X)
        y = np.rint(100 * y / np.max(np.abs(y)))
        start = 250 + 576 * (j % 2)
        w[j // 2, start:start + 576] = 128 - np.r_[y[-64:], y]
    return w, labels(b)


def check(matlab, temp, export_demo=False):
    vectors = read_bits(matlab / "prbs_expected.mem")
    dec = engine.decode_tx_1223(labels(vectors))
    assert dec["ok"].all() and list(dec["seq"]) == list(range(65532, 65536)) + list(range(8))
    assert engine.prbs31_payload_check(dec)["post_errors"] == 0
    print("PASS 12 reference vectors including wrap 65535 -> 0")
    single = np.repeat(vectors[4:5], 656, axis=0)
    single[np.arange(656), np.arange(656)] ^= 1
    dec = engine.decode_tx_1223(labels(single))
    ch = engine.prbs31_payload_check(dec)
    assert dec["ok"].all() and np.all(dec["corrected_words"] == 1)
    assert ch["post_errors"] == 0 and ch["pre_errors"] == 512
    print("PASS all 656 single-bit positions including header, payload, CRC and parity")
    dac = np.loadtxt(str(matlab / "da_out_sim_real_ip.txt"), dtype=int).reshape(-1, 1551)
    mapper = read_bits(matlab / "mapper_bits.txt")
    folder = Path("仿真示例") if export_demo else temp / "clean"
    folder.mkdir(exist_ok=True)
    d = engine.Demod()
    d.resolve_preamble(str(folder))
    clean = [write_capture(folder, 8-k, dac[k]) for k in (6, 1)]
    rows = [d.process(p) for p in clean]
    s = engine.summarize(rows)
    print("clean", [(r.get("seqs"), r.get("reason"), r.get("evm")) for r in rows])
    assert s["accepted_frames"] == 2 and s["seq_bits_total"] == 1024
    assert s["seq_ber_before"] == s["seq_ber"] == 0 and abs(s["ev_mean"] - .9363) < .0001
    assert [int(r["seqs"][0]) for r in rows] == [6, 1]
    assert np.array_equal(np.vstack([r["labels"] for r in rows]), labels(mapper[[6, 1]]))
    print("PASS XSim ADC groups 2,7 seq 6,1 meanEVM %.6f" % s["ev_mean"])
    full = d.process(write_capture(temp, 8, dac))
    all_stats = engine.summarize([full])
    assert all_stats["seq_bits_total"] == 4096 and all_stats["frame_interval_us"] == 1551
    assert all_stats["seq_pre_bit_errors"] == all_stats["seq_post_bit_errors"] == 0
    assert np.array_equal(full["labels"], labels(mapper))
    assert list(full["seqs"]) == list(range(8))
    print("PASS 8 consecutive frames, 1551 us period, all 5248 mapped bits")
    w, expected = damaged_wave(dac, mapper)
    mixed = write_capture(temp, 3, w)
    reject = write_capture(temp, 4, w[1])
    r = d.process(mixed)
    print("mixed", r.get("reason"), r.get("seqs"), r.get("corrected_words"), r.get("rejected_words"))
    assert np.array_equal(expected, r["labels"])
    assert list(r["frame_ok"]) == [True, False] and list(r["crc_ok"]) == [True, False]
    assert list(r["corrected_words"]) == [2, 0] and list(r["rejected_words"]) == [0, 1]
    assert np.isnan(r["post_bit_errors"][1]) and r["seq_bits_total"] == 512
    assert r["seq_ber_before"] == 1/512 and r["seq_ber"] == 0
    rejected = d.process(reject)
    assert np.isnan(rejected["seq_ber"]) and rejected["seq_bits_total"] == 0
    print("PASS injected faults, one corrected payload bit and one excluded frame")
    if not (Path(__file__).parent / "app.py").exists():
        return
    import app
    assert app.collect_files(str(folder)) == clean
    (temp / "1M512_3000m_12_23_9.csv").touch()
    (temp / "prbs31_1_30.csv").touch()
    assert app.collect_files(str(temp)) == [mixed, reject, str(temp / (PREFIX + "8.csv"))]
    rows, s = app.run_batch(clean + [mixed, reject], {}, str(temp))
    assert s["frames"] == 5 and s["accepted_frames"] == 3 and s["seq_bits_total"] == 1536
    assert s["crc_failures"] == 2 and s["seq_pre_bit_errors"] == 1 and s["seq_post_bit_errors"] == 0
    assert s["fec_trigger_groups"] == ["3", "4"]
    with open(s["frames_csv"], encoding="utf-8-sig") as f:
        detail = list(csv.DictReader(f))
    assert len(detail) == 5 and detail[0]["Seq"] == "6" and detail[2]["PreBitErrors"] == "1"
    assert detail[3]["Seq"] == "" and detail[3]["PostBER"] == ""
    assert detail[3]["Accepted"] == "0" and detail[3]["Compared"] == "0"
    for inputs in ([reject], [str(temp / "bad.csv")]):
        rows, s = app.run_batch(inputs, {}, str(temp))
        report = Path(s["report_html"]).read_text(encoding="utf-8")
        assert "nan%" not in report.lower() and "三角相位" not in report and "PRBS31" in report
        assert app.kpi_cards(s)[1][1] == "—"
    print("PASS CSV, HTML, mixed / rejected-only / missing input")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(sys.argv[1]) if len(sys.argv)>1 and not sys.argv[1].startswith("--") else Path(__file__).resolve().parents[1]/"MATLAB"
        check(base, Path(tmp), "--example" in sys.argv)
