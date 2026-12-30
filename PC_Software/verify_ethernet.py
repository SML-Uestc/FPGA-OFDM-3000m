"""Offline and local-only UDP tests. Run from the program folder."""
import argparse
import csv
import socket
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import of10
import offline

S=of10.SIZE
N=of10.N
sample=Path(__file__).parent/'仿真示例'/'xsim.of10'
raw=sample.read_bytes()
blocks=[raw[i:i+S] for i in range(0,len(raw),S)]


def make_packet(i,body):
    return of10.HEADER.pack(b'OF10',1,0,N,i & of10.MASK,i*N,0,0,of10.RATE)+body


def rows(s):
    with (Path(s["result_dir"])/"逐帧统计.csv").open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def verify(folder):
    clean=offline.analyse(sample,folder)
    assert clean["frames"]==clean["accepted"]==3 and clean["unique"]==103
    assert clean["missing"]==0 and clean["fpga_dropped"]==5760 and clean["otr"]==2
    assert clean["payload_bits"]==1536 and clean["pre_errors"]==clean["post_errors"]==0
    assert [v["Seq"] for v in rows(clean)]==["0","1","2"]
    print("PASS XSim 103 packets, 3 PRBS frames, 5760 FPGA drops")
    damaged=folder/"damaged.of10"
    b=blocks.copy()
    b[4],b[5]=b[5],b[4]
    b.insert(6,b[5])
    b.remove(blocks[35])
    damaged.write_bytes(b"".join(b)+b"partial")
    s=offline.analyse(damaged,folder)
    assert (s["missing"],s["duplicate"],s["reordered"],s["fpga_dropped"],s["tail_bytes"])==(1,1,1,5760,7),s
    assert [v["Seq"] for v in rows(s)]==["0","2"],s
    print("PASS reorder, duplicate, packet loss, partial tail and gap isolation")
    z=bytes(1280)
    order=of10.Order()
    for i in (4294967294,4294967295,0x100000000,0x100000001,0,1):
        order.push(make_packet(i,z))
    order.finish()
    assert order.s['resets']==1 and order.s['missing']==0
    assert not order.push(b"invalid")
    print("PASS 32-bit packet sequence wrap, reset and invalid datagrams")
    # The 3-frame waveform is repeated without a gap. All alignment phases
    # must produce one result per physical frame across processing windows.
    body=b"".join(p[32:] for p in blocks[:76])
    signal=np.frombuffer(body,dtype='>u2')
    start=int(rows(clean)[0]['StartSample_10M'])
    train=signal[start-60:start-60+3*15510].tobytes()
    assert len(train)==3*15510*2
    for prefix in (0,1400,14150,15442,15448,15450,15451):
        x=bytes(prefix*2)+train*8+bytes(2*2000)
        file=folder/("cont_%d.of10"%prefix)
        file.write_bytes(b"".join(make_packet(j,x[a:a+1280]) for j,a in enumerate(range(0,len(x)-1279,1280))))
        s=offline.analyse(file,folder)
        r=rows(s)
        assert [int(v["Seq"]) for v in r]==[0,1,2]*8,(prefix,s,[(v['Seq'],v['StartSample_10M']) for v in r])
        assert not s["post_errors"] and not s["missing"]
    print("PASS 7 boundary placements, 24 physical frames each")


def local_rx(folder,count=31250):
    # A dedicated loopback socket; nothing is sent on a physical network.
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as check:
        check.bind(("127.0.0.1",0))
        port=check.getsockname()[1]
    stop,ready=threading.Event(),threading.Event()
    results=[]
    def rx():
        results.append(of10.capture(folder,"127.0.0.1",stop,lambda s:ready.set(),
                              port=port,multicast=False,source="127.0.0.1"))
    worker=threading.Thread(target=rx,daemon=True)
    worker.start()
    assert ready.wait(4)
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as tx:
            t0=time.perf_counter()
            body=bytes(1280)
            for i in range(count):
                if i%64==0:
                    dt=t0+i*64e-6-time.perf_counter()
                    if dt>0:
                        time.sleep(dt)
                tx.sendto(make_packet(i,body),("127.0.0.1",port))
            elapsed=time.perf_counter()-t0
            time.sleep(.5)
    finally:
        stop.set()
        worker.join(4)
    s=results[0]
    print("LOCAL UDP packets",s["received"],"sent",count,"missing",s["missing"],
          "offered Mbps",round(count*S*8/elapsed/1e6,2),"file bytes",s['bytes'])
    assert s["missing"]==0 and s["received"]==count
    assert Path(s["path"]).stat().st_size==S*count


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    options=parser.add_mutually_exclusive_group()
    options.add_argument("--offline", action="store_true")
    options.add_argument("--loopback", action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if not args.loopback:
            verify(Path(tmp))
        if not args.offline:
            local_rx(Path(tmp))
