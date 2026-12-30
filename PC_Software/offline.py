"""Bounded-memory demodulation of contiguous runs from an OF10 capture."""
import csv
import json
from pathlib import Path
import numpy as np
import engine
import of10
import stream_report as sr


class Decoder:
    # Own frames by preamble start in [0,STEP). Right overlap lets an OFDM
    # frame cross any UDP packet or processing block boundary.
    STEP = 8 * 15510
    OVERLAP = 14400

    def __init__(self, writer, gaps, charts):
        self.d = engine.Demod(dict(scale=10,adc_avg=1,timing_lo=-30,timing_hi=10,max_frames=14))
        self.d.set_preamble(engine.BUNDLED_PRE)
        self.buf=bytearray()
        self.base=0
        self.end=None
        self.seg=0
        self.last=None
        self.last_id=None
        self.writer=writer
        self.gaps=gaps
        self.ids=set()
        self.stats=dict(frames=0,accepted=0,rejected=0,crc_failures=0,corrected=0,
                        uncorrectable=0,pre_errors=0,post_errors=0,id_jumps=0,
                        runs=0,empty_runs=0,evm_sum=0.,evm_max=0.,sync_gaps=0)
        self.run_start_frames=0
        self.charts=charts
        self.stats.update(interval_sum=0, interval_n=0)

    def packet(self,p,h,cut):
        _,idx,_,_=h
        if cut:
            if self.end is not None:
                self.flush()
                self.gaps.writerow([self.seg, self.end, idx, max(idx-self.end,0),
                                    "重启或回退" if idx<self.end else "采样中断"])
            self.seg+=1
            self.stats["runs"]=self.seg
            self.last=None
            self.last_id=None
            self.base=idx
            self.run_start_frames=self.stats["frames"]
        self.buf.extend(p[of10.HEADER.size:])
        self.end=idx+of10.N
        if len(self.buf)>=(self.STEP+self.OVERLAP)*2:
            self.block(self.STEP)
            del self.buf[:2*self.STEP]
            self.base+=self.STEP

    def flush(self):
        if len(self.buf)>=2*14020:
            self.block(len(self.buf)//2)
        self.buf.clear()
        if self.end is not None and self.run_start_frames==self.stats["frames"]:
            self.stats["empty_runs"]+=1

    def block(self, limit):
        x=np.frombuffer(self.buf, dtype=">u2").astype(np.float64)
        if x.max()>50127:
            raise ValueError("滑动和超出 ADC 允许范围，文件可能损坏")
        # The FPGA already combined 49 ADC readings. No second moving average.
        r=self.d.process_samples(x/49.0)
        if not r["ok"]:
            return
        for j,rel in enumerate(r["start_sample"]):
            if rel>=limit:
                continue
            start=self.base+int(rel)
            if self.last is not None and start-self.last<13000:
                continue
            ok=bool(r["frame_ok"][j])
            s=self.stats
            if self.last is not None and start-self.last>23265:
                s["sync_gaps"]+=1
                self.gaps.writerow([self.seg,self.last,start,"","同步峰间隔过长"])
            interval=""
            if self.last is not None and start-self.last<=23265:
                delta=start-self.last
                s["interval_sum"]+=delta
                s["interval_n"]+=1
                interval="%.1f"%(delta/10)
            self.last=start
            s["frames"]+=1
            s["accepted"]+=int(ok)
            s["rejected"]+=int(not ok)
            s["crc_failures"]+=int(not r["crc_ok"][j])
            s["corrected"]+=int(r["corrected_words"][j])
            s["uncorrectable"]+=int(r["rejected_words"][j])
            e1,e2=r["evm"][2*j:2*j+2]
            s["evm_sum"]+=float(e1+e2)
            s["evm_max"]=max(s["evm_max"],float(e1),float(e2))
            seq=pre=post=payload=""
            jump=""
            if ok:
                seq=int(r["seqs"][j])
                self.ids.add(seq)
                if self.last_id is not None:
                    jump=int(seq!=(self.last_id+1)%65536)
                    s["id_jumps"]+=jump
                pre=int(r["pre_bit_errors"][j])
                post=int(r["post_bit_errors"][j])
                s["pre_errors"]+=pre
                s["post_errors"]+=post
                payload=r["payload_bytes"][j].tobytes().hex().upper()
            self.last_id=seq if ok else None
            row=[s["frames"],self.seg,start,seq,int(r["crc_ok"][j]),int(ok),
                 int(r["corrected_words"][j]),int(r["rejected_words"][j]),int(ok),pre,post,
                 pre/512 if ok else "",post/512 if ok else "",float(e1),float(e2),jump,
                 int(r["shift"][2*j]),int(r["shift"][2*j+1]),payload,
                 float((e1+e2)/2),interval]
            for q in r["cpc"][2*j:2*j+2]:
                row.append(float(q) if np.isfinite(q) else "")
            # Keep the original hard decisions for an exact pre-FEC comparison.
            row.append(r["pre_payload_bytes"][j].tobytes().hex().upper() if ok else "")
            self.charts.add(r,j)
            self.writer.writerow(row)


    def summary(self):
        s=self.stats.copy()
        n=s["frames"]
        bits=s["accepted"]*512
        s.update(payload_bits=bits,unique_ids=len(self.ids),mean_evm=s["evm_sum"]/(2*n) if n else None,
                 reject_rate=s["rejected"]/n if n else None,
                 pre_ber=s["pre_errors"]/bits if bits else None,
                 post_ber=s["post_errors"]/bits if bits else None)
        s["confidence_method"]="Clopper-Pearson / one-sided / accepted payload bits"
        for v in (95,99):
            # Keep upper95/upper99 for compatibility with previous OF10 reports.
            for stage,key in (("pre","pre_upper"), ("post","upper")):
                s[key+str(v)]=engine.clopper_pearson_upper(s[stage+"_errors"],bits,v/100.) if bits else None
        self.charts.finish(s)
        return s


def pct(v):
    return "—" if v is None else "%.6g%%" % (v*100)


def summary_text(s):
    return "\n".join([
        "接收 %d 包    有效去重 %d    缺包 %d (%.5f%%)    重复 %d    乱序恢复 %d    过晚 %d" %
        (s["received"],s["unique"],s["missing"],s["loss_pct"],s["duplicate"],s["reordered"],s["late"]),
        "FPGA 丢弃 %d 点    总缺口 %d 点    过量程 %d 次    间断 %d 处    计数异常 %d    重启 %d" %
        (s["fpga_dropped"],s["sample_gaps"],s["otr"],s["discontinuities"],s["counter_errors"],s["resets"]),
        "完整帧 %d    通过 %d    拒收 %d (%s)    CRC 失败 %d    纠正 %d 码字    不可纠 %d" %
        (s["frames"],s["accepted"],s["rejected"],pct(s["reject_rate"]),s["crc_failures"],s["corrected"],s["uncorrectable"]),
        "PRBS31 纠错前 %s    纠错后 %s    比较 %d bit    帧号跳变 %d    平均 EVM %s" %
        (pct(s["pre_ber"]),pct(s["post_ber"]),s["payload_bits"],s["id_jumps"],
         "—" if s["mean_evm"] is None else "%.4f%%"%s["mean_evm"]),
        "无完整帧的连续段 %d    同步峰间隔异常 %d    无效记录 %d    末尾不完整字节 %d" %
        (s["empty_runs"],s["sync_gaps"],s["invalid"],s["tail_bytes"])
    ] + ["%s  %s  %s"%(k,v,n) for k,v,n,_ in sr.cards(s)] + sr.confidence_lines(s))


def analyse(path, folder=None, update=None, stop=None, supply_v=None, supply_ma=None, tx_us=None, rx_us=None):
    params=sr.inputs(supply_v,supply_ma,tx_us,rx_us)
    path=Path(path)
    length=path.stat().st_size
    if length<of10.SIZE:
        raise ValueError("记录长度不足一个数据包")
    out=Path(folder or path.parent)/("解调_"+path.stem+"_"+of10.timestamp())
    out.mkdir(parents=True)
    with (out/"逐帧统计.csv").open("w",encoding="utf-8-sig",newline="") as f, \
         (out/"采样缺口.csv").open("w",encoding="utf-8-sig",newline="") as gf, path.open("rb") as stream, \
         (out/"帧图谱.bin").open("wb") as cache:
        writer=csv.writer(f)
        writer.writerow(["Frame","Run","StartSample_10M","Seq","CRC_OK","Accepted","CorrectedWords",
                         "RejectedWords","Compared","PreBitErrors","PostBitErrors","PreBER","PostBER",
                         "EVM1_pct","EVM2_pct","SeqJump","Shift1_10M","Shift2_10M","PayloadHex","EVMMean_pct","Interval_us","CP1","CP2","PrePayloadHex"])
        gaps=csv.writer(gf)
        gaps.writerow(["Run","ExpectedOrLast","Next","MissingSamples","Reason"])
        d=Decoder(writer,gaps,sr.PlotWriter(cache))
        order=of10.Order(d.packet)
        count=0
        stopped=False
        total=length//of10.SIZE
        while count<total:
            if stop is not None and stop.is_set():
                stopped=True
                break
            buf=stream.read(min(total-count,512)*of10.SIZE)
            if not buf or len(buf)%of10.SIZE:
                raise IOError("读取中断，采集文件可能仍在写入")
            for i in range(0,len(buf),of10.SIZE):
                order.push(buf[i:i+of10.SIZE])
            count+=len(buf)//of10.SIZE
            if update:
                update(count/total,d.stats["frames"])
        order.finish()
        d.flush()
        if not order.s["unique"] and not stopped:
            raise ValueError("未识别到完整 OF10 数据包，请选择新版上位机保存的记录")
    s=order.snapshot()
    s.update(d.summary())
    s.update(source_file=str(path),result_dir=str(out),tail_bytes=length%of10.SIZE,stopped=stopped,
             sample_rate=of10.RATE,archive_records=total,processed_records=count,
             is_demo=path.name.lower()=="xsim.of10")
    sr.metrics(s,params)
    (out/"统计.json").write_text(json.dumps(s,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    sr.write_confidence_csv(s)
    sr.write_html(s,summary_text(s))
    return s
