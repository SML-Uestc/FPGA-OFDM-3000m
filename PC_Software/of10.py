"""OF10 v1 binary UDP acquisition. Archive retains arrival order, including duplicates."""
import collections
import datetime
import json
import os
from pathlib import Path
import queue
import socket
import struct
import threading
import time

GROUP = "239.255.30.1"
SOURCE = "192.168.1.10"
PORT = 5001
RATE = 10000000
N = 640
HEADER = struct.Struct(">4sBBHIQIII")
SIZE = HEADER.size + N*2
MASK = (1 << 32)-1


def header(packet):
    if len(packet) != SIZE:
        return None
    magic, ver, flags, n, seq, index, drop, otr, rate = HEADER.unpack_from(packet)
    if (magic != b"OF10" or ver != 1 or flags != 0 or n != N or rate != RATE
            or index % N or (index - drop - N*seq) & MASK):
        return None
    return seq, index, drop, otr


class Order:
    """Bounded reorder window; missing counts refer only to observed endpoints."""
    def __init__(self, emit=None):
        self.emit = emit
        self.pending = {}
        self.recent = collections.deque(maxlen=96)
        self.last = None
        self.s = dict(received=0, unique=0, missing=0, fpga_dropped=0, duplicate=0,
                      reordered=0, late=0, invalid=0, resets=0, discontinuities=0,
                      otr=0, sample_gaps=0, counter_errors=0)

    def push(self, packet):
        h = header(packet)
        if h is None:
            self.s["invalid"] += 1
            return False
        self.s["received"] += 1
        seq, index, drop, otr = h
        if self.last is not None:
            delta = (seq - self.last[0]) & MASK
            # A board reset causes both counters to rewind. Never bridge sessions.
            # Link negotiation can hide the first thousands of packets after reset.
            # Treat a large rewind as a new run even if the first packet isn't #0.
            if index < self.last[1] and self.last[1]-index > N*96:
                self.finish()
                self.s["resets"] += 1
                self.last = None
                self.recent.clear()
            elif index in self.pending or (index <= self.last[1] and index in self.recent):
                self.s["duplicate"] += 1
                return True
            elif index < self.last[1]:
                self.s["late"] += 1
                return True
            elif delta != 1:
                self.pending[index] = (h,packet)
                if len(self.pending) < 32:
                    return True
                self._flush_first()
                self._drain()
                return True
            elif self.pending:
                self.s["reordered"] += 1
        self._deliver(h,packet)
        self._drain()
        return True

    def _drain(self):
        while self.pending:
            k = min(self.pending)
            if ((self.pending[k][0][0] - self.last[0]) & MASK) != 1:
                break
            self._flush_first()

    def _flush_first(self):
        h,p = self.pending.pop(min(self.pending))
        self._deliver(h,p)

    def finish(self):
        while self.pending:
            self._flush_first()

    def _deliver(self, h, packet):
        seq,idx,drop,otr = h
        prev = self.last
        cut = prev is None
        if prev is not None:
            missing = ((seq-prev[0]) & MASK)-1
            skipped = (drop-prev[2]) & MASK
            diff = idx-prev[1]-N
            self.s["otr"] += (otr-prev[3]) & MASK
            if missing < 0 or diff != missing*N+skipped:
                self.s["counter_errors"] += 1
                cut = True
            else:
                self.s["missing"] += missing
                self.s["fpga_dropped"] += skipped
            if diff != 0:
                self.s["sample_gaps"] += max(diff,0)
                cut = True
        if cut and self.s["unique"]:
            self.s["discontinuities"] += 1
        self.last=h
        self.recent.append(idx)
        self.s["unique"] += 1
        if self.emit:
            self.emit(packet,h,cut)

    def snapshot(self):
        s=self.s.copy()
        s["loss_pct"] = 100*s["missing"]/max(1,s["unique"]+s["missing"])
        s["pending"]=len(self.pending)
        return s


def interfaces():
    try:
        ips = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        ips = []
    return list(dict.fromkeys(['192.168.1.102'] + [x for x in ips if x.startswith("192.168.1.")] + ips + ["0.0.0.0"]))


def open_socket(interface, port, multicast=True):
    s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16*1024*1024)
        s.bind(("" if multicast else interface, port))
        if multicast:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                         socket.inet_aton(GROUP)+socket.inet_aton(interface))
        s.settimeout(0.15)
        return s
    except Exception:
        s.close()
        raise


def probe(interface, stop, timeout=3.0):
    """Passively verify the source and OF10 header without consuming the capture port afterwards."""
    with open_socket(interface, PORT) as sock:
        end=time.monotonic()+timeout
        while time.monotonic()<end and not stop.is_set():
            try:
                data,addr=sock.recvfrom(65535)
            except socket.timeout:
                continue
            if addr[0]==SOURCE and header(data) is not None:
                return header(data)
    if not stop.is_set():
        raise TimeoutError("未收到来自 192.168.1.10 的有效 OF10 包，请检查 GE_0、固件、网卡和防火墙。")


def timestamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def capture(folder, interface, stop, update, seconds=0, port=PORT, multicast=True, source=SOURCE):
    """Record valid datagrams. An unfinished .part can be decoded up to its last full record."""
    if not 0 <= seconds < float("inf"):
        raise ValueError("采集时长必须为非负秒数")
    folder=Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target=folder/("RX_"+timestamp()+".of10")
    part=Path(str(target)+".part")
    order=Order()
    chunks=queue.Queue(maxsize=128)
    errors=[]
    written=[0]
    foreign=0
    def writer(f):
        try:
            while True:
                buf=chunks.get()
                if buf is None:
                    break
                if f.write(buf)!=len(buf):
                    raise OSError("磁盘写入不完整")
                written[0]+=len(buf)
            f.flush()
            os.fsync(f.fileno())
        except Exception as ex:
            errors.append(ex)

    with open_socket(interface,port,multicast) as sock, part.open("xb",buffering=1024*1024) as f:
        worker=threading.Thread(target=writer,args=(f,),daemon=True)
        worker.start()
        start=last=time.monotonic()
        last_packets=0
        first_packet=None
        batch=bytearray()
        def info(now):
            s=order.snapshot()
            s.update(path=str(part), elapsed=now-start, bytes=written[0], foreign=foreign,
                     interface=interface, port=port, multicast=GROUP if multicast else "",
                     source=source, buffer_bytes=sock.getsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF),
                     mbps=(s["received"]-last_packets)*SIZE*8/max(now-last,0.001)/1e6,
                     seconds_data=s["unique"]*N/RATE)
            return s
        try:
            update(info(start))
            while not stop.is_set():
                if errors:
                    raise errors[0]
                try:
                    pkt, addr=sock.recvfrom(65535)
                    if source and addr[0]!=source:
                        foreign+=1
                    elif order.push(pkt):
                        if first_packet is None:
                            first_packet=time.monotonic()
                        batch.extend(pkt)
                        if len(batch)>=SIZE*128:
                            try:
                                chunks.put_nowait(batch)
                            except queue.Full:
                                raise OSError("磁盘写入跟不上采集速度，已停止并保留已写入的数据")
                            batch=bytearray()
                except socket.timeout:
                    pass
                now=time.monotonic()
                if now-last>=0.4:
                    update(info(now))
                    last=now
                    last_packets=order.s["received"]
                if seconds and first_packet is not None and now-first_packet>=seconds:
                    break
        finally:
            for item in (batch,None):
                while worker.is_alive():
                    try:
                        chunks.put(item,timeout=0.2)
                        break
                    except queue.Full:
                        continue
            worker.join()
            if errors:
                raise errors[0]
            order.finish()
            state=info(time.monotonic())
    if written[0]!=order.s["received"]*SIZE:
        raise OSError("记录长度异常，请检查 .part 文件")
    if not written[0]:
        raise ValueError("没有收到有效 OF10 数据。请检查网卡、固件、网线和防火墙。")
    part.rename(target)
    state.update(path=str(target),mbps=written[0]*8/max(state["elapsed"],0.001)/1e6)
    target.with_suffix(".json").write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
    return state
