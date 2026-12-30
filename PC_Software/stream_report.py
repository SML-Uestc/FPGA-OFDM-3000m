"""Shared numeric definitions, per-frame plot store and offline report."""
import csv
import json
import math
from html import escape
from pathlib import Path
import numpy as np

CLOCK = 10000000
ACTIVE_US = 250 + 2*(64+512)
PILOTS = [11,20,29,46,64,81,99]
BINS = [i for i in range(11,100) if i not in PILOTS]
LEVELS = np.array([-61.,-20.,20.,61.])
# Each cache record contains exactly two OFDM symbols and one averaged FFT power spectrum.
PLOT = np.dtype([('z','<c8',(2,82)),('p','<f4',(256,))])
COLUMNS = ["序号","帧号","状态","CRC","EVM1 %","EVM2 %","均值 %","纠正","不可纠","前错 bit","后错 bit",
           "计入 bit","定时 1/2","CP 1","CP 2","前 BER","后 BER","帧间隔 μs","起点 (10M)","段","帧号跳变"]
WIDTHS = [61,63,92,54,72,72,72,53,60,66,66,65,83,66,66,88,88,96,120,46,82]


def inputs(supply_v=None, supply_ma=None, tx_us=None, rx_us=None):
    def numeric(x):
        return None if x is None or not str(x).strip() else float(x)
    v,ma,t,r = map(numeric,(supply_v,supply_ma,tx_us,rx_us))
    if v is None and supply_v is None:
        v=5.0
    if any(x is not None and not math.isfinite(x) for x in (v,ma,t,r)):
        raise ValueError("请输入有限数值")
    if (v is not None and v<=0) or (ma is not None and (ma<0 or v is None)):
        raise ValueError("供电电压应大于 0，电流为非负数，未测请留空")
    if (t is None)!=(r is None) or (r is not None and (r<t or not math.isfinite(r-t))):
        raise ValueError("请同时填写同一时基下的收发时间，接收完成时间不能早于发送起点")
    mw=v*ma if ma is not None else None
    if mw is not None and not math.isfinite(mw):
        raise ValueError("请核实输入功率")
    return dict(supply_v=v,supply_ma=ma,power_mw=mw,tx_us=t,rx_us=r,
                end_to_end_us=r-t if t is not None else None)


def metrics(s, params):
    s.update(params)
    # Count internal holes in elapsed signal time, never infer the duration of a board reset.
    duration=(s['unique']*640 + s['sample_gaps'])/CLOCK
    timed=duration>0 and not (s["resets"] or s["counter_errors"] or s["invalid"])
    period=s['interval_sum']/s['interval_n']/10 if s['interval_n'] else None
    s.update(sample_seconds=s['unique']*640/CLOCK,observation_s=duration if timed else None,
             goodput_kbps=s['payload_bits']/1000/duration if timed and s["frames"] else None,
             frame_interval_us=period,serialization_us=ACTIVE_US,
             mapped_kbps=656000/period if period else None,
             nominal_kbps=512000/1551,ofdm_symbols=s["frames"]*2,
             delay_source="同步时间手填" if s["end_to_end_us"] is not None else "未测端到端",
             power_source="电压与总电流手填" if s["power_mw"] is not None else "未测")


def val(n, unit="", digits=2):
    return "—" if n is None else ("%.*f"%(digits,n))+unit


def confidence_rows(s):
    for name,key,upper in [("纠错前","pre","pre_upper"),("纠错后","post","upper")]:
        yield (name,s["payload_bits"],s[key+"_errors"] if s["payload_bits"] else None,
               s[key+"_ber"],s.get(upper+"95"),s.get(upper+"99"))


def conf_num(v):
    return "—" if v is None else ("0" if v==0 else "%.6g"%v)


def confidence_lines(s):
    if not s['payload_bits']:
        return ["BER 单侧置信上界　95% —　99% —　无可比较载荷"]
    return [("%s BER 单侧置信上界　95%% %s　99%% %s"%(stage,conf_num(u95),conf_num(u99)))
            for stage,_,_,_,u95,u99 in confidence_rows(s)]


def write_confidence_csv(s):
    with (Path(s["result_dir"])/"误码率置信上界.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["阶段","比较位数","错误位数","实测 BER","95% 单侧上界","99% 单侧上界"])
        writer.writerows(confidence_rows(s))


def confidence_html(s):
    rows=["<h2>误码率单侧置信上界</h2><section><div style='overflow:auto'><table><thead><tr>",
          "<th>阶段</th><th>比较位数</th><th>错误位数</th><th>实测 BER</th><th>95% 上界</th><th>99% 上界</th></tr></thead><tbody>"]
    for stage,n,k,rate,u95,u99 in confidence_rows(s):
        cells=[stage,format(n,",d"),format(k,",d") if k is not None else "—",
               conf_num(rate),conf_num(u95),conf_num(u99)]
        rows.append("<tr>"+"".join("<td>"+v+"</td>" for v in cells)+"</tr>")
    rows.append("</tbody></table></div><p>以上均为比值。按独立同分布位错误假设，用单侧 Clopper–Pearson 法计算。"
                "只计入校验通过的载荷。零误码时，上界为 1 − (1 − 置信水平)<sup>1/N</sup>，N 为比较位数。"
                "置信上界与实际观测误码率分开报告。</p>"
                "<a href='误码率置信上界.csv'>下载误码率置信上界 CSV</a></section>")
    return "".join(rows)


def cards(s):
    delay=s["end_to_end_us"]
    p=s['power_mw']
    flagged = s["rejected"] or s["post_errors"] or not s["payload_bits"]
    return [
        ("有效载荷速率",val(s["goodput_kbps"]," kbit/s"),
         "通过 {:,} / {:,} 帧  ·  拒收 {:,}".format(s['accepted'],s['frames'],s['rejected']),"#1068a6"),
        ("PRBS31 纠错后误码率","—" if not s["payload_bits"] else "%.5g%%"%(100*s['post_ber']),
         "{:,} / {:,} bit".format(s['post_errors'],s['payload_bits']) if s["payload_bits"] else "无可比较载荷",
         "#b34222" if flagged else "#08765e"),
        ("传输延时 · 端到端" if delay is not None else "传输延时 · 单帧发送",
         val(delay," μs",3) if delay is not None else val(s['serialization_us']," μs",0),
         ("同步时间差" if delay is not None else "端到端未测")+"  ·  周期 "+val(s["frame_interval_us"]," μs"),"#7650af"),
        ("供电功率",("未测" if p is None else val(p/1000," W",3) if p>=1000 else "%.5g mW"%p),
         "填入电压和总电流" if p is None else "%g V × %g mA"%(s['supply_v'],s['supply_ma']),"#a65319")]


def errors(z):
    ref=LEVELS[np.abs(z.real[...,None]-LEVELS).argmin(-1)] + 1j*LEVELS[np.abs(z.imag[...,None]-LEVELS).argmin(-1)]
    return np.sum(abs(z-ref)**2,axis=0),np.sum(abs(ref)**2,axis=0)


class PlotWriter:
    def __init__(self,stream):
        self.stream=stream
        self.psum=np.zeros(256)
        self.esum=np.zeros(82)
        self.rsum=np.zeros(82)
        self.record=np.empty(1,dtype=PLOT)

    def add(self,r,j):
        sl=slice(2*j,2*j+2)
        z=r['symbols'][sl]
        p=r['symbol_power'][sl].mean(axis=0)
        self.record['z'][0]=z
        self.record['p'][0]=p
        self.stream.write(self.record.tobytes())
        self.psum+=p
        err,ref=errors(z)
        self.esum+=err
        self.rsum+=ref

    def finish(self,s):
        s.update(plot_format=1,plot_record_bytes=PLOT.itemsize,
                 spectrum_power_sum=self.psum.tolist(),error_power_sum=self.esum.tolist(),
                 ideal_power_sum=self.rsum.tolist())


def plots(s, index=None):
    """Index is zero-based. Read only the selected frame or representative pairs for the global plots."""
    n=s['frames']
    if not n:
        return None
    store=Path(s['result_dir'])/'帧图谱.bin'
    if store.stat().st_size!=n*PLOT.itemsize:
        raise IOError("帧图谱文件不完整，请重新解调记录")
    if index is not None and not 0<=index<n:
        raise IndexError(index)
    idx=[index] if index is not None else np.linspace(0,n-1,min(n,24),dtype=int)
    with store.open('rb') as f:
        buf=bytearray()
        for i in idx:
            f.seek(int(i)*PLOT.itemsize)
            buf.extend(f.read(PLOT.itemsize))
    data=np.frombuffer(buf,dtype=PLOT)
    z=data['z'].reshape(-1,82).astype(np.complex128)
    if index is None:
        p=np.asarray(s['spectrum_power_sum'])
        err,ref=np.asarray(s['error_power_sum']),np.asarray(s['ideal_power_sum'])
    else:
        p=data['p'][0].astype(float)
        err,ref=errors(z)
    db=10*np.log10(np.maximum(p,1e-12))
    db-=np.median(db[10:99])
    sub=100*np.sqrt(err/np.maximum(ref,1e-12))
    return z,db,sub


def status(r):
    if r['Accepted']=='0':
        return "拒收"
    if int(r['PostBitErrors']):
        return "载荷不符"
    if r['SeqJump']=='1':
        return "帧号跳变"
    if int(r['CorrectedWords']):
        return "纠错通过"
    return "通过"


def cells(r):
    def f(key):
        return "%.4f"%float(r[key]) if r[key] else "—"
    def ber(key):
        return "%.4g"%float(r[key]) if r[key] else "—"
    return [r["Frame"],r["Seq"] or "—",status(r),"通过" if r["CRC_OK"]=='1' else "失败",
            f('EVM1_pct'),f('EVM2_pct'),f('EVMMean_pct'),r['CorrectedWords'],r['RejectedWords'],
            r['PreBitErrors'] or "—",r['PostBitErrors'] or "—","512" if r['Compared']=='1' else "0",
            r['Shift1_10M']+'/'+r['Shift2_10M'],f('CP1'),f('CP2'),ber('PreBER'),ber('PostBER'),
            r['Interval_us'] or '—',r['StartSample_10M'],r['Run'],{'1':'是','0':'否'}.get(r['SeqJump'],'—')]


class FrameTable:
    """Index only byte offsets and IDs. The generated CSV has one numeric record per physical line."""
    def __init__(self,folder):
        from array import array
        self.path=Path(folder)/'逐帧统计.csv'
        self.locations=array('Q')
        self.ids=array('i')
        self.flags=array('B')
        with self.path.open('rb') as f:
            self.keys=next(csv.reader([f.readline().decode('utf-8-sig')]))
            pos=f.tell()
            for line in f:
                a=line.split(b',',12)
                self.locations.append(pos)
                self.ids.append(int(a[3] or -1))
                self.flags.append((1 if a[5]==b'0' else 0) | (2 if int(a[6]) else 0) |
                                  (4 if int(a[10] or 0) else 0) | (8 if line.split(b',')[15]==b'1' else 0))
                pos+=len(line)
        self.ids=np.asarray(self.ids)
        self.flags=np.asarray(self.flags)

    def records(self,indices):
        with self.path.open('rb') as f:
            for index in indices:
                f.seek(self.locations[int(index)])
                yield dict(zip(self.keys,next(csv.reader([f.readline().decode('utf-8')]))))

    def page(self,indices):
        for record in self.records(indices):
            yield cells(record)

def write_html(s, summary):
    import sys
    app=sys.modules.get('__main__')
    if not hasattr(app,'svg_scatter3'):
        import app
    folder=Path(s["result_dir"])
    with (folder/'解调报告.html').open('w',encoding='utf-8') as file:
        put=file.write
        put("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OFDM 以太网解调报告</title>
<style>
*{box-sizing:border-box}body{max-width:1420px;padding:25px;margin:auto;background:#f4f7fa;color:#1b354b;
font:14px/1.65 "Microsoft YaHei",sans-serif}h1{font-size:24px;margin:0}h2{font-size:17px;margin:22px 0 8px}
small{font-size:12px;color:#536c80;overflow-wrap:anywhere}.panels{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
article,section,pre{background:white;padding:13px 16px;border:1px solid #d4e0e9;border-radius:7px}
article{border-top:3px solid}b{font:600 23px/1.6 'Segoe UI',sans-serif;display:block}
pre{font:inherit;white-space:pre-wrap}.note{color:#a44316;font-weight:bold}.plots{display:flex;align-items:center;justify-content:space-evenly;flex-wrap:wrap;gap:8px}
svg{max-width:100%;height:auto}table{font-size:12px;border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{white-space:nowrap;text-align:right;border-bottom:1px solid #e1eaf2;padding:5px 8px}
th{position:sticky;top:0;color:#244460;background:#daeaf5}tr:nth-child(even){background:#f5f9fc}tbody tr:hover{background:#def1f8}
tr.bad td{background:#ffe4df}tr.fix td{background:#fff2cf}button,input,select{padding:5px 10px;margin:3px;border:1px solid #9db4ca;background:white;border-radius:4px;color:#123c61}
button{cursor:pointer}button:disabled{opacity:.4}a{color:#106099;text-decoration:none}
@media print{body{padding:0}.tools{display:none}.plots{break-inside:avoid}}
</style><body><h1>OFDM 以太网解调报告</h1>""")
        put('<small>PRBS31　/　双符号　/　10 MS/s　/　%s</small>'%escape(s["source_file"]))
        if s["is_demo"]:
            put('<p class="note">XSim 仿真示例，含一次人为设置的 FIFO 堵塞。</p>')
        if s["stopped"] or s["tail_bytes"] or s["source_file"].endswith('.part'):
            put('<p class="note">记录或分析不完整，仅统计已处理部分。</p>')
        if s["post_errors"] or s["rejected"] or not s["frames"] or s["discontinuities"] or s["id_jumps"] or s['sync_gaps']:
            put('<p class="note">检测到拒收、载荷不符、采样间断、帧号或同步异常中的一项或多项，请结合下方计数核查。</p>')
        put('<h2>通信指标</h2><div class="panels">')
        for title,value,sub,color in cards(s):
            put('<article style="border-color:%s"><small>%s</small><b style="color:%s">%s</b><small>%s</small></article>'%
                (color,title,color,escape(value),escape(sub)))
        put('</div><p>有效载荷速率按通过帧数 × 512 bit 除以观测时长计算，包含首尾包间可定位的采样缺口。'
            '观测时长 %s，标称载荷速率 %.2f kbit/s，按帧周期估算的映射速率 %s。</p>'%
            (val(s['observation_s'],' s',6),s['nominal_kbps'],val(s['mapped_kbps'],' kbit/s')))
        put('<p>单帧发送时长由前导和两个带 CP 的符号决定，共 1,402 μs，不含帧尾空闲。'
            '帧周期 %s，使用同一连续段内的 %d 个相邻同步间隔估计。'%(
                val(s['frame_interval_us'],' μs',3),s['interval_n']))
        put('OF10 未携带同步发送时间，端到端传输延时未测量。' if s['end_to_end_us'] is None else
            '端到端传输延时由手填的同一帧同步时间求差，接收完成 %.6f μs，发送起点 %.6f μs。'%(s['rx_us'],s['tx_us']))
        put('供电功率按手填电压 × 总电流计算，未填写电流时不作推算。</p>')
        put(confidence_html(s))
        put('<h2>采样与纠错统计</h2><pre>'+escape(summary)+'</pre>')
        put('<p>帧号覆盖 %d / 65,536，纠错前后载荷错位 %d → %d。拒收帧不参与 BER，表内 BER 为比值。'
            '采样缺口按首尾可观测包计算，过量程按计数器增量计算。</p>'%(s['unique_ids'],s['pre_errors'],s['post_errors']))
        put('<h2>逐帧结果</h2><p><a href="逐帧统计.csv">全部帧 CSV</a>　<a href="采样缺口.csv">采样缺口</a>　<a href="统计.json">统计 JSON</a></p>')
        if not s["frames"]:
            put("<p>未找到完整双符号帧，请检查采集时长及信号。</p></body></html>")
            return
        put("""<section><div class="tools"><select id="pick"><option>全部帧</option><option>仅拒收</option><option>有纠错</option>
<option>载荷不符</option><option>帧号跳变</option></select><button id="prev">上一页</button><span id="page"></span>
<button id="next">下一页</button>　<input id="jump" style="width:120px" type="number" min="1" placeholder="记录序号"><button id="go">定位</button>
<span id="hint"></span></div><div style="max-height:490px;overflow:auto" id="view"><table><thead><tr>""")
        put(''.join('<th>'+x+'</th>' for x in COLUMNS))
        put('</tr></thead><tbody id="rows"></tbody></table></div><noscript>启用 JavaScript 分页，或打开全部帧 CSV。</noscript></section>')
        put('<script>const allRows=[\n')
        with (folder/'逐帧统计.csv').open(encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                put(json.dumps(cells(r),ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+',\n')
        put("""];
const el=id=>document.getElementById(id), size=100;
let list=allRows,k=0;
function show(target){
 const n=Math.ceil(list.length/size);
 el('page').textContent='  '+(n?k+1:0)+' / '+n+' 页 · '+list.length+' 帧  ';
 el('prev').disabled=k===0;el('next').disabled=k+1>=n;
 const body=el('rows');body.textContent='';el('view').scrollTop=0;el('hint').textContent='';
 for(const r of list.slice(k*size,k*size+size)){
  let tr=body.insertRow();
  if(r[2]=='纠错通过')tr.className='fix';else if(r[2]!='通过')tr.className='bad';
  for(const v of r)tr.insertCell().textContent=v;
  if(+r[0]===target){tr.style.outline='2px solid #1686cf';el('view').scrollTop=tr.offsetTop-45;}
 }
}
el('prev').onclick=()=>{k--;show()};el('next').onclick=()=>{k++;show()};
el('pick').onchange=()=>{k=0;list=allRows.filter(r=>[true,r[2]=='拒收',+r[7]>0,r[2]=='载荷不符',r[20]=='是'][el('pick').selectedIndex]);show()};
el('go').onclick=()=>{let j=Number(el('jump').value);if(!Number.isInteger(j)||j<1||j>allRows.length){el('hint').textContent='请输入有效记录序号';return}
 list=allRows;el('pick').selectedIndex=0;k=Math.floor((j-1)/size);show(j)};
show();
</script>""")
        z,db,sub=plots(s)
        put('<h2>星座与频域分布</h2><section><small>频谱和逐子载波 EVM 使用全部解调帧。星座与三维图均匀选取 %d 帧，每帧保留两个符号的全部 82 个数据子载波。三维横轴为展示符号序号。</small><div class="plots">'%(len(z)//2))
        # Preserve both symbols in every displayed pair.
        put(app.svg_scatter([(float(x.real),float(x.imag)) for x in z.ravel() if abs(x.real)<=74 and abs(x.imag)<=74],LEVELS,w=360,h=360,title="16-QAM 星座图"))
        put('<div>'+app.svg_line([dict(x=list(range(1,257)),y=list(db),label="功率谱")],w=640,h=194,ylabel="dB",title="接收频谱 · 相对带内中值 / FFT bin",ylim=(-65,15)))
        put(app.svg_line([dict(x=BINS,y=list(sub),label="EVM")],w=640,h=194,title="逐子载波 EVM / FFT bin")+'</div></div></section>')
        put('<h2>三维分布</h2><section class="plots">')
        for data,axis in [(z.real,'实部'),(z.imag,'虚部')]:
            put(app.svg_scatter3(data,xlabel="展示符号",ylabel="子载波索引",zlabel=axis,title="均衡后频谱"+axis,w=510,h=340,maxpts=4200))
        put('</section></body></html>')
