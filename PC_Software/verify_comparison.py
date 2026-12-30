"""Regression checks for payload bytes, bit positions, ILA, OF10 and rejected records."""
from pathlib import Path
import csv
import tempfile
import numpy as np
import engine
import offline
import stream_report
import payload_compare as pc


def check(folder):
    assert pc.selection("1，3-5,5",6)==[0,2,3,4]
    for val in ("0","1-7","1,2,3,4,5,6,7","6-5","-2","bad","1-999999999999"):
        try:
            pc.selection(val,8)
        except ValueError:
            continue
        raise AssertionError(val)
    for seq in (65535,0,1,21374):
        data=np.packbits(engine.prbs31_payload(seq)).tobytes()
        bad=bytearray(data)
        bad[0]^=128
        bad[63]^=1
        r=pc.frame(seq,data,bad,2,0,2)
        assert not r["post"]["errors"] and r["pre"]["errors"]==[1,512]
        mismatch=pc.frame(seq,bad,bad,0,2,2)
        assert mismatch["post"]["errors"]==[1,512]
        try:
            pc.frame(seq,bad,bad,0,0,2)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupt row not detected")
    out=folder/'export.csv'
    pc.write_csv(out,[(0,mismatch),(7,pc.rejected(False,1))],"post")
    with out.open(encoding='utf-8-sig') as f:
        data=list(csv.reader(f))
    assert len(data)==66 and data[1][7]=="1" and data[64][7]=="512"
    assert data[65][8]=="无法核对" and data[65][1]==""
    base=Path(__file__).parent/'仿真示例'
    s=offline.analyse(base/'xsim.of10',folder)
    table=stream_report.FrameTable(s["result_dir"])
    for i in range(3):
        v=pc.ethernet_frame(table,i)
        assert v["seq"]==i and v["ref"]==v["post"]["data"]==v["pre"]["data"]
    demod=engine.Demod()
    demod.resolve_preamble(str(base))
    for p in base.glob("*.csv"):
        row=demod.process(str(p))
        assert row["ok"]
        for j in range(row["frames"]):
            v=pc.ila_frame(row,j,p.stem)
            assert v["ref"]==v["post"]["data"]==v["pre"]["data"]
    print("PASS range validation, seq wrap, bit 1/512, pre/post, CSV, ILA and OF10")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))

