"""Ethernet-first Tk workspace. Device access and decoding run outside the Tk event loop."""
import math
import os
import queue
import shutil
import threading
import time
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
import of10
import offline
import stream_report as sr
from payload_compare import ComparisonTab, ethernet_frame

BG,INK,MUTED,BLUE,LINE="#eff3f8","#163552","#536d85","#0868aa","#d6e1ec"
FONT="Microsoft YaHei UI"
PAGE=200


def label(parent,text="",fg=INK,bg=None,bold=False,size=9,**kw):
    return tk.Label(parent,text=text,bg=bg or parent.cget('bg'),fg=fg,
                    font=(FONT,size,"bold" if bold else "normal"),anchor="w",**kw)


def button(parent,text,func,primary=False):
    b=tk.Button(parent,text=text,command=func,relief="flat",bd=0,padx=11,pady=4,
                bg=BLUE if primary else "#e6eff7",fg="white" if primary else INK,
                activebackground="#084e83" if primary else "#cde3f4",
                activeforeground="white" if primary else INK,highlightthickness=0,
                font=(FONT,9,"bold" if primary else "normal"),cursor="hand2",
                disabledforeground="#91a3b4",takefocus=True)
    return b


class Workspace:
    def __init__(self,root,app,args):
        self.root,self.app=root,app
        self.base=Path(app.APP_DIR)
        self.events=queue.Queue()
        self.cancel=threading.Event()
        self.active=self.result=self.table=self.ila=None
        self.redraw_id=None
        self.closing=False
        self.chart_index=None
        self.page=0
        self.visible=np.array([],int)
        self.locked=[]
        self.net_stats=None
        self.auto=tk.BooleanVar(value=True)
        self.nic=tk.StringVar(value=of10.interfaces()[0])
        self.out=tk.StringVar(value=getattr(args,'out',None) or str(self.base/'连续采集'))
        self.src=tk.StringVar(value=getattr(args,'decode',None) or "")
        self.seconds=tk.StringVar(value="10")
        def initial(key,default=""):
            x=getattr(args,key,None)
            return str(x) if x is not None else default
        self.v=tk.StringVar(value=initial('supply_v','5'))
        self.ma=tk.StringVar(value=initial('supply_ma'))
        self.tx=tk.StringVar(value=initial('tx_us'))
        self.rx=tk.StringVar(value=initial('rx_us'))
        root.title("OFDM 批量解调上位机  ·  以太网  |  PRBS31 "+app.APP_VER)
        root.configure(bg=BG)
        root.geometry("%dx%d"%(min(1380,root.winfo_screenwidth()-40),min(930,root.winfo_screenheight()-85)))
        root.minsize(1050,675)
        style=ttk.Style(root)
        if 'vista' in style.theme_names():
            style.theme_use('vista')
        style.configure("Rx.Treeview",rowheight=25,font=(FONT,9),background="white",foreground=INK)
        style.configure("Rx.Treeview.Heading",font=(FONT,9,"bold"))
        style.map("Rx.Treeview",background=[('selected','#165d96')],foreground=[('selected','white')])
        style.configure('Rx.TNotebook.Tab',font=(FONT,9,'bold'),padding=(12,5))
        style.configure('Rx.TCheckbutton',background="white",foreground=INK,font=(FONT,9))
        head=tk.Frame(root,bg="#133653",padx=14,pady=8)
        head.pack(fill="x")
        label(head,"OFDM   /   以太网采集与解调","white",bold=True,size=13).pack(side="left")
        label(head,"  PRBS31   ·   3000 m   ·   "+app.APP_VER,"#b6d4ea").pack(side="left",padx=10)
        button(head,"ILA 批量解调",self.open_ila).pack(side="right")
        self.expand=button(head,"收起参数",self.toggle)
        self.expand.pack(side="right",padx=8)
        self.link=label(head,"●  等待检测","#b4d5ed",bold=True)
        self.link.pack(side="right",padx=8)
        body=tk.Frame(root,bg=BG)
        body.pack(fill="both",expand=True,padx=12,pady=8)
        self.top=tk.Frame(body,bg=BG)
        self.top.pack(fill="x")
        self.build_cards(self.top)
        self.controls=tk.Frame(self.top,bg="white",highlightbackground=LINE,highlightthickness=1,padx=10,pady=7)
        self.controls.pack(fill="x",pady=(6,0))
        self.build_inputs()
        self.build_results(body)
        self.src.trace_add("write",self.source_changed)
        self.clear()
        self.log("选择有线网卡后检测连接，或直接打开 OF10 记录。0 秒表示持续采集。")
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(80,self.tick)
        if self.src.get() and getattr(args,'auto',False):
            root.after(350,lambda:self.run("decode"))

    def build_cards(self,parent):
        bar=tk.Frame(parent,bg=BG)
        bar.pack(fill="x")
        self.cards=[]
        for i in range(4):
            bar.columnconfigure(i,weight=1,uniform="metrics")
            frame=tk.Frame(bar,bg="white",highlightthickness=1,highlightbackground=LINE)
            frame.grid(row=0,column=i,padx=(0 if i==0 else 6,0),sticky="nsew")
            stripe=tk.Frame(frame,width=4)
            stripe.pack(side="left",fill="y")
            inside=tk.Frame(frame,bg="white",padx=11,pady=4)
            inside.pack(side="left",fill="both",expand=True)
            labels=[label(inside,fg=MUTED),label(inside,bold=True,size=15),label(inside,fg=MUTED,size=8)]
            for lb in labels:
                lb.pack(fill="x")
            self.cards.append((stripe,*labels))

        band=tk.Frame(parent,bg="#e1edf8",padx=10,pady=4)
        band.pack(fill="x",pady=(4,0))
        label(band,"BER 单侧置信上界",INK,bold=True).pack(side="left",padx=(0,9))
        self.conf_mode=ttk.Combobox(band,values=["纠错后","纠错前"],state="readonly",width=8)
        self.conf_mode.current(0)
        self.conf_mode.bind("<<ComboboxSelected>>",self.confidence)
        self.conf_mode.pack(side="left")
        self.limits=[]
        for text in ("95% 上界","99% 上界"):
            label(band,text,MUTED).pack(side="left",padx=(18,6))
            number=tk.Label(band,bg=band.cget("bg"),fg="#104d7d",font=("Segoe UI",11,"bold"),anchor="w",width=15)
            number.pack(side="left")
            self.limits.append(number)
        self.conf_note=label(band,fg=MUTED,size=8)
        self.conf_note.pack(side="right",padx=4)

    def confidence(self,*_):
        s=self.result
        pre=self.conf_mode.current()==1
        key="pre_upper" if pre else "upper"
        for level,number in zip(("95","99"),self.limits):
            bound=s.get(key+level) if s else None
            number.configure(text=self.app.sci_sup(bound,4) if bound is not None else "—")
        if s and s["payload_bits"]:
            self.conf_note.config(text="{:,} 错 / {:,} bit   ·   独立位假设，按比值显示".format(
                s["pre_errors" if pre else "post_errors"],s["payload_bits"]))
        else:
            self.conf_note.config(text="无可比较载荷" if s else "Clopper–Pearson   ·   仅统计通过帧载荷")

    def update_cards(self,s=None):
        self.confidence()
        items=sr.cards(s) if s is not None else [
            ("有效载荷速率","—","512 bit / 通过帧","#1068a6"),
            ("PRBS31 纠错后误码率","—","拒收帧单列统计","#08765e"),
            ("传输延时 · 单帧发送","—","同步收发时间可选填","#7650af"),
            ("供电功率","—","供电电压 × 总电流","#a65319")]
        for (stripe,t,v,n),(title,value,note,col) in zip(self.cards,items):
            stripe.config(bg=col)
            t.config(text=title)
            v.config(text=value,fg=col)
            n.config(text=note)

    def lock(self,w):
        self.locked.append(w)
        return w

    def field(self,parent,var,width=8):
        return self.lock(ttk.Entry(parent,textvariable=var,width=width,font=("Segoe UI",10)))

    def build_inputs(self):
        box=self.controls
        box.columnconfigure(1,weight=1)
        def row(i,name):
            label(box,name,BLUE,bold=True).grid(row=i,column=0,sticky="w",padx=(0,14),pady=3)
            frame=tk.Frame(box,bg="white")
            frame.grid(row=i,column=1,sticky="ew",pady=3)
            return frame
        net=row(0,"01   以太网")
        self.combo=self.lock(ttk.Combobox(net,textvariable=self.nic,values=of10.interfaces(),width=16,font=("Segoe UI",10)))
        self.combo.pack(side="left")
        self.nic.trace_add("write",lambda *_:self.link.config(text="●  等待检测",fg="#b4d5ed"))
        self.lock(button(net,"刷新网卡",self.refresh)).pack(side="left",padx=5)
        self.lock(button(net,"检测连接",lambda:self.run("probe"))).pack(side="left")
        label(net,"GE_0   ·   192.168.1.10   →   239.255.30.1 : 5001    /    10 MS/s",MUTED).pack(side="left",padx=12)
        self.folder_btn=button(net,"打开目录",self.open_dir)
        self.folder_btn.pack(side="right")
        folder=row(1,"02   保存到")
        self.lock(button(folder,"浏览目录",self.pick_folder)).pack(side="right")
        self.field(folder,self.out).pack(side="left",fill="x",expand=True,padx=(0,6))
        run=row(2,"03   连续采集")
        label(run,"时长").pack(side="left")
        self.field(run,self.seconds).pack(side="left",padx=5)
        label(run,"秒   ·   0 为连续",MUTED).pack(side="left")
        self.lock(ttk.Checkbutton(run,text="保存后自动解调",variable=self.auto,style="Rx.TCheckbutton")).pack(side="left",padx=12)
        self.start=self.lock(button(run,"开始采集",lambda:self.run("record"),True))
        self.start.pack(side="left")
        self.stop=button(run,"停止并保存",self.halt)
        self.stop.config(state='disabled')
        self.stop.pack(side="left",padx=(6,0))
        self.space=label(run,fg=MUTED)
        self.space.pack(side="right")
        self.seconds.trace_add('write',self.show_size)
        self.show_size()
        off=row(3,"04   离线解调")
        self.decode=self.lock(button(off,"开始离线解调",lambda:self.run('decode'),True))
        self.decode.pack(side="right")
        self.lock(button(off,"仿真示例",self.example)).pack(side="right",padx=6)
        self.lock(button(off,"选择记录",self.choose)).pack(side="right")
        self.field(off,self.src).pack(side="left",fill="x",expand=True,padx=(0,6))
        settings=row(4,"05   测量输入")
        for name,var,w in [("电压 V",self.v,5),("总电流 mA",self.ma,7),("发送起点 μs",self.tx,10),("接收完成 μs",self.rx,10)]:
            label(settings,name).pack(side="left")
            self.field(settings,var,w).pack(side="left",padx=(5,13))
        label(settings,"同一帧、同一时基，未测留空",MUTED,size=8).pack(side="left")
        self.reportbtn=button(settings,"打开报告",self.open_report)
        self.reportbtn.pack(side="right")
        status=tk.Frame(box,bg="#edf5fb",padx=8,pady=5)
        status.grid(row=5,column=0,columnspan=2,sticky="ew",pady=(4,0))
        self.state=label(status,"就绪",BLUE,bold=True,width=17)
        self.state.pack(side="left")
        self.progress=ttk.Progressbar(status,maximum=100,length=130)
        self.progress.pack(side="left",padx=(3,10))
        self.info=label(status,"选择网卡或已保存的 .of10 记录",fg=INK)
        self.info.pack(side="left",fill="x",expand=True)
        self.detail=label(box,"",fg=MUTED,size=8)
        self.detail.grid(row=6,column=0,columnspan=2,sticky="ew",pady=(3,0))
        self.idle_detail()

    def idle_detail(self):
        self.detail.config(text="50 MS/s ADC    /    49 点求和    /    5 倍抽取    /    FFT 512    /    CP 64    /    每帧双符号    /    CRC16 + 汉明纠错 + 16 路交织",fg=MUTED)

    def build_results(self,body):
        self.bar=tk.Frame(body,bg=BG)
        self.bar.pack(fill="x",pady=(6,4))
        label(self.bar,"绘图范围",MUTED).pack(side="left")
        self.group=tk.StringVar(value="全部帧")
        cb=ttk.Combobox(self.bar,textvariable=self.group,values=["全部帧","选中帧"],state="readonly",width=9)
        cb.pack(side="left",padx=5)
        cb.bind("<<ComboboxSelected>>",self.scope)
        self.caption=label(self.bar,"",fg=INK,bold=True)
        self.caption.pack(side="left",padx=6,fill="x",expand=True)
        self.nb=ttk.Notebook(body,style="Rx.TNotebook")
        self.nb.pack(fill="both",expand=True)
        self.tabs=[]
        for text in ("逐帧结果","星座图","频域分布","三维分布","日志","数据对比"):
            tab=tk.Frame(self.nb,bg='white',padx=6,pady=5)
            self.nb.add(tab,text=text)
            self.tabs.append(tab)
        table,con,freq,cube,log,compare=self.tabs
        self.compare=ComparisonTab(compare)
        self.txt=tk.Text(log,bg="#fbfcfe",fg=INK,font=(FONT,9),wrap="word",height=4,relief="flat")
        scroll=ttk.Scrollbar(log,command=self.txt.yview)
        self.txt.config(yscrollcommand=scroll.set,state="disabled")
        scroll.pack(side="right",fill="y")
        self.txt.pack(fill="both",expand=True)
        page=tk.Frame(table,bg="white")
        page.pack(fill="x",pady=(0,4))
        self.filter=ttk.Combobox(page,values=["全部帧","仅拒收","有纠错","载荷不符","帧号跳变"],width=10,state="readonly")
        self.filter.current(0)
        self.filter.bind("<<ComboboxSelected>>",self.filter_rows)
        self.filter.pack(side="left")
        self.prev=button(page,"上一页",lambda:self.move(-1))
        self.prev.pack(side="left",padx=(6,0))
        self.page_label=label(page,"",fg=MUTED)
        self.page_label.pack(side="left",padx=6)
        self.nxt=button(page,"下一页",lambda:self.move(1))
        self.nxt.pack(side="left")
        self.which=ttk.Combobox(page,values=["记录序号","帧号"],width=9,state="readonly")
        self.which.current(0)
        self.which.pack(side="left",padx=(10,4))
        self.target=ttk.Entry(page,width=9)
        self.target.pack(side="left")
        self.target.bind("<Return>",self.jump)
        button(page,"定位",self.jump).pack(side="left",padx=5)
        label(page,"单击选帧，双击查看星座图",MUTED,size=8).pack(side="right",padx=4)
        wrap=tk.Frame(table,bg='white')
        wrap.pack(fill="both",expand=True)
        wrap.columnconfigure(0,weight=1)
        wrap.rowconfigure(0,weight=1)
        self.tv=ttk.Treeview(wrap,columns=sr.COLUMNS,style="Rx.Treeview",show="headings",selectmode='browse',height=4)
        for key,w in zip(sr.COLUMNS,sr.WIDTHS):
            self.tv.column(key,anchor="center",width=w,minwidth=w,stretch=False)
            self.tv.heading(key,text=key)
        sy=ttk.Scrollbar(wrap,command=self.tv.yview)
        sx=ttk.Scrollbar(wrap,orient='horizontal',command=self.tv.xview)
        self.tv.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.tv.grid(row=0,column=0,sticky="nsew")
        sy.grid(row=0,column=1,sticky="ns")
        sx.grid(row=1,column=0,sticky="ew")
        self.tv.tag_configure('bad',background="#ffe4de",foreground="#9c3316")
        self.tv.tag_configure('fixed',background="#fff1c9")
        self.tv.tag_configure('odd',background="#f2f7fc")
        self.tv.bind("<<TreeviewSelect>>",self.select)
        self.tv.bind("<Double-1>",self.double)
        self.plotnote={}
        for pane in (con,freq,cube):
            self.plotnote[pane]=label(pane,"",MUTED)
            self.plotnote[pane].pack(fill='x')
        def canvas(p,side="top"):
            c=tk.Canvas(p,bg="white",width=200,height=105,highlightthickness=0)
            c.pack(fill="both",expand=True,side=side)
            return c
        self.cloud=self.app.Chart(canvas(con))
        self.spectrum=self.app.Chart(canvas(freq))
        self.sub=self.app.Chart(canvas(freq))
        for plot in (self.cloud,self.spectrum,self.sub):
            plot.cv.bind("<Configure>",self.schedule_plot)
        tools=tk.Frame(cube,bg="white")
        tools.pack(fill="x",pady=2)
        for name,a,e in [('默认 3D',-37.5,30),('沿符号轴看',0,0),('沿子载波轴看',-90,0),('俯视',-90,89)]:
            button(tools,name,lambda a=a,e=e:self.view(a,e)).pack(side="left",padx=2)
        label(tools,"左键拖动旋转，双击复位",MUTED,size=8).pack(side="left",padx=10)
        panes=tk.Frame(cube,bg="white")
        panes.pack(fill="both",expand=True)
        self.three=[self.app.Scatter3(canvas(panes,"left"),title="均衡后频谱"+dim,zlabel=dim,
                                      xlabel="展示符号序号",ylabel="数据子载波索引",maxpts=4200)
                    for dim in ("实部","虚部")]
        self.nb.bind("<<NotebookTabChanged>>",self.schedule_plot)

    def log(self,text):
        self.txt.config(state='normal')
        self.txt.insert("end",time.strftime("%H:%M:%S  ")+text+"\n")
        self.txt.see('end')
        self.txt.config(state="disabled")

    def clear(self):
        self.compare.reset()
        self.table=self.result=None
        self.chart_index=None
        self.group.set("全部帧")
        self.update_cards()
        self.reportbtn.config(state='disabled')
        self.filter.current(0)
        self.filter_rows()
        self.caption.config(text="解调后显示每一帧的 CRC、纠错、EVM 和载荷误码")
        for plot in (self.cloud,self.spectrum,self.sub):
            plot.cv.delete('all')
        for p in self.three:
            p.set_data([])
        for note in self.plotnote.values():
            note.config(text="选择已保存的记录并开始解调")
        self.nb.select(0)

    def source_changed(self,*_):
        if not self.active:
            if self.result:
                self.clear()
            self.net_stats=None
            self.state.config(text="已选择记录" if self.src.get() else "就绪",fg=BLUE)
            self.progress['value']=0
            self.info.config(text="点击开始离线解调，或选择其他记录")
            self.idle_detail()

    def filter_rows(self,*_):
        self.page=0
        self.visible=np.array([],int)
        if self.table:
            f=self.filter.current()
            self.visible=(np.arange(len(self.table.ids)) if f<=0 else
                          np.flatnonzero(self.table.flags & (1<<(f-1))))
        self.fill_page()

    def move(self,direction):
        self.page+=direction
        self.fill_page()

    def fill_page(self):
        self.tv.delete(*self.tv.get_children())
        n=len(self.visible)
        pages=(n+PAGE-1)//PAGE
        self.page=max(0,min(self.page,pages-1))
        self.prev.config(state="normal" if self.page>0 else "disabled")
        self.nxt.config(state="normal" if self.page+1<pages else "disabled")
        self.page_label.config(text="%d / %d 页   ·   %s 帧"%(self.page+1 if n else 0,pages,format(n,',')))
        seq=self.visible[self.page*PAGE:(self.page+1)*PAGE]
        if len(seq):
            for idx,values in zip(seq,self.table.page(seq)):
                tag='fixed' if values[2]=='纠错通过' else 'bad' if values[2]!='通过' else 'odd' if idx%2 else ''
                self.tv.insert('','end',iid=str(idx),values=values,tags=(tag,))
            self.tv.yview_moveto(0)

    def jump(self,*_):
        if self.table is None:
            return
        try:
            k=int(self.target.get())
            if self.which.current()==0:
                idx=k-1
                if not 0<=idx<len(self.table.ids):
                    raise ValueError()
            else:
                if not 0<=k<65536:
                    raise ValueError()
                found=np.flatnonzero(self.table.ids==k)
                if not len(found):
                    raise ValueError()
                later=found[found>(-1 if self.chart_index is None else self.chart_index)]
                idx=int(later[0] if len(later) else found[0])
            self.filter.current(0)
            self.visible=np.arange(len(self.table.ids))
            self.page=idx//PAGE
            self.fill_page()
            self.tv.selection_set(str(idx))
            self.tv.see(str(idx))
            self.tv.focus(str(idx))
            self.select()
        except ValueError:
            messagebox.showinfo("记录定位","未找到对应记录。序号从 1 开始，拒收帧没有可信帧号。",parent=self.root)

    def select(self,*_):
        sel=self.tv.selection()
        if sel and self.table:
            self.chart_index=int(sel[0])
            self.group.set("选中帧")
            self.scope()

    def double(self,event):
        item=self.tv.identify_row(event.y)
        if item:
            self.tv.selection_set(item)
            self.select()
            self.nb.select(1)

    def scope(self,*_):
        if not self.table or not self.result['frames']:
            self.group.set("全部帧")
            return
        if self.group.get()=="选中帧" and self.chart_index is None:
            if len(self.visible):
                self.chart_index=int(self.visible[self.page*PAGE])
                self.tv.selection_set(str(self.chart_index))
            else:
                self.group.set("全部帧")
        if self.group.get()=="全部帧":
            self.tv.selection_remove(*self.tv.selection())
            self.caption.config(text=self.summary_title())
        else:
            key=self.chart_index
            row=next(self.table.page([key]))
            self.caption.config(text="第 %s 帧   ·   帧号 %s   ·   %s   ·   EVM %s%% / %s%%   ·   纠正 %s   ·   不可纠 %s"%
                                (row[0],row[1],row[2],row[4],row[5],row[7],row[8]))
        if self.group.get()=="选中帧":
            self.compare.follow(self.chart_index)
        else:
            self.compare.follow(0)
        self.schedule_plot()

    def summary_title(self):
        s=self.result
        return ("仿真  ·  " if s["is_demo"] else "")+("部分结果  ·  " if s['stopped'] else "")+(
            "通过 %s / %s   ·   CRC 失败 %s   ·   纠正 %s   ·   不可纠 %s   ·   平均 EVM %s   ·   帧号覆盖 %s"%
            (s['accepted'],s['frames'],s['crc_failures'],s['corrected'],s['uncorrectable'],
             sr.val(s['mean_evm'],'%',3),s['unique_ids']))

    def schedule_plot(self,*_):
        if self.redraw_id is not None:
            self.root.after_cancel(self.redraw_id)
        self.redraw_id=self.root.after(60,self.draw)

    def draw(self):
        self.redraw_id=None
        which=self.nb.index("current")
        if which not in (1,2,3) or not self.result or not self.result["frames"]:
            return
        idx=self.chart_index if self.group.get()=="选中帧" else None
        try:
            z,p,sub=sr.plots(self.result,idx)
        except (IOError,ValueError) as ex:
            self.plotnote[self.tabs[which]].config(text=str(ex))
            return
        caption=("第 %s 帧   ·   两个 OFDM 符号"%(idx+1) if idx is not None else
                 "全部 %s 帧   ·   点图均匀展示 %s 帧"%(self.result["frames"],len(z)//2))
        if which==1:
            self.cloud.constellation(z,sr.LEVELS,maxpts=4100)
            caption+="   ·   每个符号 82 个数据子载波，橙色十字为理想电平"
        elif which==2:
            self.spectrum.line([dict(x=list(range(1,257)),y=p)],title="接收频谱 · 相对带内中值",xlabel="FFT bin",ylabel="dB",
                               ylim=(-65,15),vlines=[(k,"#e99582") for k in sr.PILOTS],legend=False)
            self.sub.line([dict(x=sr.BINS,y=sub)],title="逐子载波 EVM",xlabel="FFT bin",ylabel="EVM / %",legend=False)
            caption=("全记录平均" if idx is None else "第 %s 帧"%(idx+1))+"   ·   FFT 512，红色虚线为导频位置"
        else:
            self.three[0].set_data(z.real)
            self.three[1].set_data(z.imag)
            caption+="   ·   每个展示帧依次显示符号 1、2，保留全部数据子载波"
        self.plotnote[self.tabs[which]].config(text=caption)

    def view(self,a,e):
        for p in self.three:
            p.set_view(a,e)

    def refresh(self):
        ips=of10.interfaces()
        self.combo.config(values=ips)
        self.nic.set(ips[0])

    def show_size(self,*_):
        try:
            n=float(self.seconds.get().strip() or 0)
            if not math.isfinite(n) or n<0:
                raise ValueError()
            self.space.config(text=("约 %.1f MB"%(n*20.5) if n else "约 1.23 GB / 分钟"))
        except ValueError:
            self.space.config(text="时长须为非负数")

    def toggle(self):
        if self.controls.winfo_manager():
            self.controls.pack_forget()
            self.expand.config(text="展开参数")
        else:
            self.controls.pack(fill="x",pady=(6,0))
            self.expand.config(text="收起参数")

    def open_ila(self):
        if not self.ila or not self.ila.winfo_exists():
            self.ila=self.app.launch_ila(parent=self.root)
        self.ila.deiconify()
        self.ila.lift()

    def pick_folder(self):
        d=filedialog.askdirectory(parent=self.root,title="采集与报告保存目录")
        if d:
            self.out.set(d)

    def choose(self):
        d=self.out.get()
        path=filedialog.askopenfilename(parent=self.root,title="选择已保存的 OF10 记录",
             initialdir=d if os.path.isdir(d) else str(self.base),
             filetypes=[("OF10 采集文件","*.of10 *.of10.part"),("所有文件","*.*")])
        if path:
            self.src.set(path)

    def example(self):
        self.src.set(str(self.base/'仿真示例'/'xsim.of10'))
        self.info.config(text="XSim 仿真示例，含人为 FIFO 堵塞。点击开始离线解调。")

    def open_dir(self):
        folder=Path(self.result['result_dir'] if self.result else self.out.get())
        try:
            if not folder.is_dir():
                raise IOError("目录尚未生成，请先采集、解调或选择已有目录。")
            os.startfile(str(folder.resolve()))
        except OSError as ex:
            messagebox.showinfo("打开目录",str(ex),parent=self.root)

    def open_report(self):
        if self.result:
            try:
                os.startfile(str(Path(self.result['result_dir'])/'解调报告.html'))
            except OSError as ex:
                messagebox.showerror("打开报告",str(ex),parent=self.root)

    def run(self,kind):
        if self.active or self.closing:
            return
        try:
            addr=self.nic.get().strip()
            seconds=0.
            params={}
            src=self.src.get().strip()
            folder=Path(self.out.get().strip()).expanduser().resolve()
            if kind in ('probe','record'):
                import ipaddress
                if not addr or ipaddress.IPv4Address(addr).is_multicast:
                    raise ValueError("请选择电脑有线网卡的 IPv4 地址")
            if kind=='record':
                seconds=float(self.seconds.get().strip() or '0')
                if not math.isfinite(seconds) or seconds<0:
                    raise ValueError("采集时长必须为非负秒数")
            if kind=='decode' or (kind=='record' and self.auto.get()):
                params=sr.inputs(self.v.get(),self.ma.get(),self.tx.get(),self.rx.get())
                params={k:params[k] for k in ('supply_v','supply_ma','tx_us','rx_us')}
            if kind=='decode' and not os.path.isfile(src):
                raise ValueError("请先选择已保存的 OF10 文件或载入仿真示例")
            if kind!='probe':
                if not self.out.get().strip():
                    raise ValueError("请选择保存目录")
                folder.mkdir(parents=True,exist_ok=True)
                reserve=(max(256e6,seconds*(23e6 if self.auto.get() else 20.5e6)+64e6)
                         if kind=='record' else os.path.getsize(src)*.11+12e6)
                if shutil.disk_usage(str(folder)).free<reserve:
                    raise ValueError("磁盘空间不足，请换一个保存目录或缩短时长")
        except (OSError,ValueError) as ex:
            messagebox.showerror("请检查输入",str(ex),parent=self.root)
            return
        if kind!='probe':
            self.clear()
            self.net_stats=None
            self.progress['value']=0
            self.detail.config(text="采集期间不做离线计算，文件完成保存后再解调。" if kind=='record' else "正在读取 "+src,fg=MUTED)
            self.info.config(text=str(folder) if kind=='record' else Path(src).name)
        self.cancel.clear()
        self.active=kind
        for w in self.locked:
            w.config(state="disabled")
        self.expand.config(state="disabled")
        self.stop.config(state="normal",text={"record":"停止并保存","probe":"取消检测","decode":"停止解调"}[kind])
        self.state.config(text={"record":"等待数据","decode":"解调中","probe":"检测中"}[kind],fg=BLUE)
        if kind!='decode':
            self.link.config(text="●  监听中",fg="#ffdc90")
        self.log({"record":"开始采集  "+addr,"decode":"开始解调  "+src,"probe":"正在等待 OF10 数据  "+addr}[kind])
        def worker():
            try:
                if kind=='record':
                    result=of10.capture(folder,addr,self.cancel,lambda x:self.events.put(("stats",x)),seconds)
                elif kind=='probe':
                    result=of10.probe(addr,self.cancel)
                else:
                    def progress(r,n):
                        self.events.put(("progress",(r,n)))
                    stats=offline.analyse(src,folder,progress,self.cancel,**params)
                    result=(stats,sr.FrameTable(stats["result_dir"]))
                self.events.put((kind,result))
            except Exception as ex:
                self.events.put(("error",(str(ex),traceback.format_exc())))
        threading.Thread(target=worker,daemon=False).start()

    def metrics(self,s,live):
        self.net_stats=s
        rate=s.get("mbps")
        if live and s['received']:
            self.link.config(text="●  收到 OF10",fg="#8ff0cc")
            try:
                duration=float(self.seconds.get().strip() or 0)
                if duration>0:
                    self.progress["value"]=min(100,100*s['seconds_data']/duration)
            except ValueError:
                pass
        prefix=("%.1f Mbit/s   ·   "%rate) if rate is not None else ""
        self.info.config(text=prefix+"{:,} 包   ·   缺包 {:,}   ·   FPGA 丢弃 {:,} 点   ·   {:.1f} MB   ·   {:.3f} s".format(
            s['received'],s['missing'],s['fpga_dropped'],s.get('bytes',s["received"]*of10.SIZE)/1e6,
            s.get('seconds_data',s['unique']*640/1e7)))
        if not s["received"] and live:
            self.info.config(text="等待首个有效包 %.1f 秒，请核对 GE_0、固件、网卡和防火墙。"%s['elapsed'])
        warn=s["missing"] or s["fpga_dropped"] or s["otr"] or s["invalid"] or s["discontinuities"]
        self.detail.config(text=("缺包率 %.5f%%   ·   重复 %d   ·   乱序恢复 %d   ·   过晚 %d   ·   无效 %d   ·   ADC 过量程 %d   ·   间断 %d   ·   重启 %d"%
                                  (s["loss_pct"],s["duplicate"],s["reordered"],s["late"],s["invalid"],s["otr"],s["discontinuities"],s["resets"])),
                           fg="#b34623" if warn else MUTED)

    def finish(self):
        self.active=None
        for w in self.locked:
            w.config(state='normal')
        self.stop.config(state="disabled",text="停止并保存")
        self.expand.config(state="normal")

    def tick(self):
        while not self.events.empty():
            tag,v=self.events.get()
            if tag=="stats":
                self.metrics(v,True)
                if not self.cancel.is_set():
                    self.state.config(text="采集中" if v['received'] else "等待数据")
                continue
            if tag=="progress":
                self.progress["value"]=100*v[0]
                if not self.cancel.is_set():
                    self.state.config(text="解调 %.1f%%"%(100*v[0]))
                    self.info.config(text="已处理 {:,} 帧    /    {}".format(v[1],Path(self.src.get()).name))
                continue
            previous=self.active
            self.finish()
            if tag=='probe':
                self.link.config(text="●  检测通过" if v else "●  已取消",fg="#8ff0cc" if v else "#b4d5ed")
                self.state.config(text="网口正常" if v else "检测已取消")
                if v:
                    self.log("已收到有效 OF10 包，序号 %d。检测已释放端口，可直接开始采集。"%v[0])
                    self.info.config(text="FPGA 192.168.1.10   ·   有效包序号 %d   ·   可开始采集"%v[0])
            elif tag=='record':
                self.src.set(v["path"])
                self.metrics(v,False)
                self.link.config(text="●  采集结束",fg="#8ff0cc")
                self.state.config(text="采集已保存")
                self.progress['value']=100
                self.log("采集文件  "+v['path'])
                self.log("已保存 %d 包，缺包 %d，FPGA 丢弃 %d 点。"%(v["received"],v["missing"],v["fpga_dropped"]))
                if self.auto.get() and not self.closing:
                    self.run("decode")
            elif tag=='decode':
                self.result,self.table=v
                self.compare.reset(len(self.table.ids),lambda i: ethernet_frame(self.table,i))
                s=self.result
                self.update_cards(s)
                self.metrics(s,False)
                if not s["stopped"]:
                    self.progress["value"]=100
                self.reportbtn.config(state="normal")
                self.state.config(text="部分结果" if s["stopped"] else "未找到完整帧" if not s["frames"] else "解调完成",
                                  fg=BLUE if s['frames'] and not s['stopped'] else "#ac421b")
                self.filter_rows()
                self.caption.config(text=self.summary_title())
                self.log(("【仿真数据】" if s['is_demo'] else "")+offline.summary_text(s))
                self.log("结果目录  "+s["result_dir"])
                if s["tail_bytes"] or s["source_file"].endswith('.part'):
                    self.log("记录不完整，末尾残余字节已排除。")
                if s["post_errors"]:
                    self.log("载荷与 PRBS31 不符，请核对发射端版本。")
                self.nb.select(0 if s["frames"] else 4)
            elif tag=='error':
                msg,trace=v
                if previous!='decode':
                    self.link.config(text="●  未确认连接",fg="#ffdc90")
                self.state.config(text="运行失败",fg="#ac421b")
                self.log("运行失败  "+msg+"\n"+trace)
                self.info.config(text=msg)
                self.nb.select(4)
        if self.closing and not self.active:
            self.root.destroy()
        else:
            self.root.after(90,self.tick)

    def halt(self):
        self.cancel.set()
        self.stop.config(state="disabled")
        self.state.config(text="正在结束…")

    def close(self):
        if self.ila and self.ila.winfo_exists():
            self.ila.lift()
            messagebox.showinfo("ILA 批量解调","请先关闭 ILA 批量解调窗口，以免中断文件写入。",parent=self.ila)
            return
        self.closing=True
        if self.active:
            self.halt()
        else:
            self.root.destroy()


def launch(app,args=None):
    root=tk.Tk()
    root.workspace=Workspace(root,app,args)
    root.mainloop()
