"""Compare actual decoded PRBS31 payloads with independently regenerated references."""
import csv
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
import engine

FONT = "Microsoft YaHei UI"
INK, DIM, GRID = "#163552", "#536d85", "#dfe8f1"
BLUE, ORANGE, BAD, GOOD = "#126fb5", "#c56a08", "#bf342b", "#08745c"


def selection(text, count):
    """Read one-based record numbers, avoiding large ranges."""
    result = []
    for token in re.split(r"[,，、]", text):
        pair = re.fullmatch(r"\s*(\d+)(?:\s*[-–~至]\s*(\d+))?\s*", token)
        if not pair:
            raise ValueError("请输入记录序号，例如 1-3 或 1,5,9")
        lo, hi = int(pair[1]), int(pair[2] or pair[1])
        if not 1 <= lo <= hi <= count:
            raise ValueError("请按升序填写区间，记录序号范围为 1 至 %d" % count)
        if hi-lo >= 6:
            raise ValueError("一次可比较 1 至 6 帧")
        for i in range(lo-1, hi):
            if i not in result:
                result.append(i)
        if len(result)>6:
            raise ValueError("一次可比较 1 至 6 帧")
    return result


def bit_positions(xor):
    return [i*8+j+1 for i,n in enumerate(xor) for j in range(8) if n & (128>>j)]


def frame(seq, post, pre, corrected, post_err, pre_err, note=""):
    """Only called for accepted frames. Never substitute expected bytes for RX."""
    ref = np.packbits(engine.prbs31_payload(seq)).tobytes()
    item = dict(seq=seq, ref=ref, corrected=corrected, note=note)
    for stage, data, errors in (("post",post,post_err),("pre",pre,pre_err)):
        if data is None:
            continue
        if len(data)!=64 or len(ref)!=64:
            raise ValueError("载荷长度异常，请重新解调")
        xor = bytes(a^b for a,b in zip(ref,data))
        pos = bit_positions(xor)
        if len(pos) != errors:
            raise ValueError("载荷和逐帧统计不一致，请重新解调")
        item[stage] = dict(data=data, xor=xor, errors=pos)
    return item


def rejected(crc_ok, rejected_words, note=""):
    why = []
    if not crc_ok:
        why.append("CRC16 失败")
    if rejected_words:
        why.append("%d 个不可纠码字" % rejected_words)
    return dict(note=note, reason="、".join(why) or "没有可信帧号")


def ethernet_frame(table, i):
    r = next(table.records([i]))
    if int(r["Frame"]) != i+1:
        raise ValueError("记录索引异常，请重新解调")
    if r["Accepted"]!="1" or r["CRC_OK"]!="1" or r["Compared"]!="1" or int(r["RejectedWords"]):
        return rejected(r["CRC_OK"]=="1",int(r["RejectedWords"]))
    pre = bytes.fromhex(r["PrePayloadHex"]) if r.get("PrePayloadHex") else None
    return frame(int(r["Seq"]), bytes.fromhex(r["PayloadHex"]),pre,
                 int(r["CorrectedWords"]),int(r["PostBitErrors"]),int(r["PreBitErrors"]),
                 "帧号跳变" if r.get("SeqJump")=="1" else "")


def ila_frame(r, j, group):
    note = "组 %s · 第 %d 帧" % (group,j+1)
    if not r["frame_ok"][j]:
        return rejected(r["crc_ok"][j],int(r["rejected_words"][j]),note)
    return frame(int(r["seqs"][j]),r["payload_bytes"][j].tobytes(),
                 r["pre_payload_bytes"][j].tobytes(),int(r["corrected_words"][j]),
                 int(r["post_bit_errors"][j]),int(r["pre_bit_errors"][j]),note)


def write_csv(path, rows, stage):
    with open(path,"w",newline="",encoding="utf-8-sig") as f:
        writer=csv.writer(f)
        writer.writerow(["记录序号","帧号","阶段","字节序号","PRBS31参考值","解调值","异或值",
                         "不同位序号（帧内从1开始）","状态","说明"])
        name = "纠错后" if stage=="post" else "纠错前"
        for index,r in rows:
            if stage not in r:
                writer.writerow([index+1,r.get("seq",""),name,"","","","","","无法核对",
                                 r.get("reason","缺少纠错前数据")])
                continue
            result=r[stage]
            for i,(a,b,c) in enumerate(zip(r["ref"],result["data"],result["xor"])):
                bits=" ".join(str(i*8+p) for p in bit_positions([c]))
                writer.writerow([index+1,r["seq"],name,i+1,a,b,c,bits,"不同" if c else "一致",r["note"]])


class ComparisonTab:
    """Two linked plots per frame, in bytes or a 64-bit window. Reads at most six frames."""
    def __init__(self,parent):
        self.parent=parent
        self.rows=[]
        self.render_id=None
        self.font=(FONT,9)
        self.bold=(FONT,9,"bold")
        self.small=(FONT,8)
        top=tk.Frame(parent,bg="white")
        top.pack(fill="x",pady=(1,4))
        def lab(text,fg=DIM):
            tk.Label(top,text=text,bg="white",fg=fg,font=self.font).pack(side="left")
        def action(text,fn,primary=False):
            w=tk.Button(top,text=text,command=fn,bg=BLUE if primary else "#e9f1f8",
                        fg="white" if primary else INK,relief="flat",bd=0,padx=8,pady=3,
                        cursor="hand2",font=self.font,highlightthickness=0)
            w.pack(side="left",padx=2)
            return w
        def combo(values,width):
            box=ttk.Combobox(top,values=values,width=width,state="readonly",font=self.font)
            box.current(0)
            box.pack(side="left",padx=(7,2))
            box.bind("<<ComboboxSelected>>",self.changed)
            return box
        lab("记录序号",INK)
        self.text=tk.StringVar(master=parent)
        self.entry=ttk.Entry(top,textvariable=self.text,width=16,font=self.font)
        self.entry.pack(side="left",padx=(5,2))
        self.entry.bind("<Return>",self.apply)
        self.apply_btn=action("对比",self.apply,True)
        self.prev=action("上一组",lambda:self.page(-1))
        self.nxt=action("下一组",lambda:self.page(1))
        self.stage=combo(["纠错后","纠错前"],7)
        self.mode=combo(["字节  1–64"]+["位  %d–%d"%(64*k+1,64*k+64) for k in range(8)],12)
        self.find=action("定位差异",self.locate)
        self.save=action("导出 CSV",self.export)
        self.result=tk.Label(top,font=self.bold,bg="white",fg=GOOD,anchor="e")
        self.result.pack(side="right",fill="x",expand=True,padx=4)
        self.bar=tk.Frame(parent,bg="#eff4f9",height=30)
        self.bar.pack(fill="x")
        self.info=tk.Label(self.bar,text="记录  /  帧号",bg="#eff4f9",fg=DIM,font=self.bold)
        self.heads=[tk.Label(self.bar,bg=bg,font=self.bold) for bg in ("#e8f3fc","#fff3e4")]
        pane=tk.Frame(parent,bg="white")
        pane.pack(fill="both",expand=True)
        self.cv=tk.Canvas(pane,bg="white",width=200,height=70,highlightthickness=0)
        self.scroll=ttk.Scrollbar(pane,command=self.scroll_view)
        self.cv.config(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right",fill="y")
        self.cv.pack(fill="both",expand=True)
        self.cv.bind("<Configure>",self.schedule)
        self.cv.bind("<Motion>",self.hover)
        self.cv.bind("<Leave>",lambda _:self.unmark())
        self.cv.bind("<MouseWheel>",lambda e:self.scroll_view("scroll",-1 if e.delta>0 else 1,"units"))
        self.reset()

    def scroll_view(self,*args):
        self.unmark()
        self.cv.yview(*args)

    def reset(self,count=0,reader=None):
        self.count,self.reader=count,reader
        self.rows=[]
        self.text.set("")
        self.stage.current(0)
        self.mode.current(0)
        self.entry.configure(state="normal" if count else "disabled")
        self.apply_btn.configure(state="normal" if count else "disabled")
        if count:
            self.follow(0)
        else:
            self.changed()

    def follow(self,start):
        if self.count:
            self.size=3
            self.show(list(range(start,min(start+3,self.count))))

    def apply(self,*_):
        if not self.count:
            return
        try:
            ids=selection(self.text.get(),self.count)
        except ValueError as e:
            messagebox.showinfo("选择记录",str(e),parent=self.parent)
            return
        self.size=len(ids)
        self.show(ids)

    def page(self,step):
        if step>0:
            lo=self.rows[-1][0]+1
            hi=min(self.count,lo+self.size)
        else:
            hi=self.rows[0][0]
            lo=max(0,hi-self.size)
        if hi>lo:
            self.show(list(range(lo,hi)))

    def show(self,ids):
        ids=sorted(ids)
        self.text.set(",".join(str(i+1) for i in ids))
        self.rows=[]
        for i in ids:
            try:
                value=self.reader(i)
            except (ValueError,KeyError,IndexError,IOError,StopIteration) as e:
                value={"reason":"无法读取记录，请重新解调  "+str(e)}
            self.rows.append((i,value))
        self.changed()

    def changed(self,*_):
        self.key="post" if self.stage.current()==0 else "pre"
        self.offset=(self.mode.current()-1)*64
        self.diff=[(k,pos) for k,(_,item) in enumerate(self.rows)
                   for pos in item.get(self.key,{}).get("errors",[])]
        self.nextdiff=0
        ok=sum(self.key in r for _,r in self.rows)
        skip=len(self.rows)-ok
        def enabled(widget,yes):
            widget.config(state="normal" if yes else "disabled")
        enabled(self.prev,self.rows and self.rows[0][0]>0)
        enabled(self.nxt,self.rows and self.rows[-1][0]+1<self.count)
        enabled(self.find,self.diff)
        enabled(self.save,ok)
        if ok:
            desc=("%d / %s 位不符"%(len(self.diff),format(ok*512,",")) if self.diff else
                  "%s 位全部一致"%format(ok*512,","))
        else:
            desc=""
        if skip:
            desc+=("  ·  " if desc else "")+"%d 帧未比较"%skip
        self.result.config(text=desc,fg=BAD if skip or self.diff else GOOD)
        self.cv.yview_moveto(0)
        self.unmark()
        self.schedule()

    def schedule(self,*_):
        if self.render_id is not None:
            self.cv.after_cancel(self.render_id)
        self.render_id=self.cv.after(35,self.draw)

    def values(self,buf):
        if self.offset<0:
            return list(buf)
        return np.unpackbits(np.frombuffer(buf,dtype=np.uint8))[self.offset:self.offset+64].tolist()

    def draw(self):
        if self.render_id is not None:
            self.cv.after_cancel(self.render_id)
            self.render_id=None
        cv=self.cv
        cv.delete("all")
        self.scale=[]
        W,H=cv.winfo_width(),cv.winfo_height()
        if W<400 or H<20:
            return
        # Fixed column headings stay aligned as the frames scroll vertically.
        stripe=max(140,round(self.info.winfo_fpixels("1i")*1.36))
        span=(W-stripe)//2
        self.info.place(x=0,y=0,width=stripe,relheight=1)
        self.bar.config(height=self.info.winfo_reqheight()+7)
        for side,head in enumerate(self.heads):
            head.place(x=stripe+side*span+1,y=0,width=span-1,relheight=1)
        self.unmark()
        if not self.rows:
            cv.config(scrollregion=(0,0,W,H))
            cv.create_text(W/2,H/2,text="解调后可在左右两图中核对同一帧的 64 个载荷字节。",font=self.bold,fill=DIM)
            return
        height=max(96 if any(item.get("note") for _,item in self.rows) else 86,
                   H//min(len(self.rows),3))
        self.height=height
        cv.config(scrollregion=(0,0,W,max(H,len(self.rows)*height)))
        binary=self.offset>=0
        self.dx=(span-62)/63
        self.origins=(stripe+42,stripe+span+42)
        for k,(index,item) in enumerate(self.rows):
            base=k*height
            top,bottom=base+12,base+height-25
            cv.create_rectangle(0,base,stripe-1,base+height-1,fill="#f7fafd",outline="")
            cv.create_line(0,base+height-1,W,base+height-1,fill=GRID)
            def title(y,text,color=INK,font=self.font):
                y=round(11+(y-17)*.84) if height<116 else y
                cv.create_text(10,base+y,anchor="w",text=text,fill=color,font=font)
            title(17,"记录 %d"%(index+1),INK,self.bold)
            title(39,"帧号  %s"%item.get("seq","—"),DIM)
            if self.key not in item:
                title(64,"无法核对",BAD,self.bold)
                reason=item.get("reason","缺少纠错前载荷，请用新版重新解调")
                msg=("拒收帧    ·    " if "seq" not in item and not reason.startswith("无法读取") else "")+reason
                cv.create_text(stripe+24,base+height/2,text=msg,fill=BAD,font=self.font,anchor="w",width=W-stripe-38)
                self.scale.append(None)
                continue
            result=item[self.key]
            err=result["errors"]
            title(62,("%d / 512 位不符"%len(err)) if err else "512 位一致",BAD if err else GOOD,self.bold)
            title(84,"纠正 %d 个码字"%item["corrected"],DIM,self.small)
            if item["note"]:
                title(103,item["note"][:14],BAD if item["note"]=="帧号跳变" else DIM,self.small)
            a,b=self.values(item["ref"]),self.values(result["data"])
            self.scale.append((a,b,top,bottom))
            cv.create_line(stripe+span,base+6,stripe+span,base+height-6,fill=GRID)
            for side,series in enumerate((a,b)):
                self.plot_side(k,side,series,top,bottom,binary)

    def plot_side(self,k,side,series,top,bottom,binary):
        """Each trace gets its own box and axes, with identical, fixed scales."""
        cv=self.cv
        a,b=self.scale[k][:2]
        color=(BLUE,ORANGE)[side]
        tag=("sent","received")[side]
        def x(i):
            return self.origins[side]+i*self.dx
        def y(value):
            return bottom-(bottom-top)*value/(1 if binary else 255)
        marks=[0,1] if binary else ([0,64,128,192,255] if bottom-top>=120 else [0,128,255])
        for v in marks:
            cv.create_line(x(0),y(v),x(63),y(v),fill=GRID)
            cv.create_text(x(0)-7,y(v),text=str(v),anchor="e",fill=DIM,font=self.small)
        for i in [0,7,15,23,31,39,47,55,63]:
            cv.create_line(x(i),top,x(i),bottom,fill=GRID,dash=(2,4))
            cv.create_text(x(i),bottom+12,text=str(i+1+max(0,self.offset)),fill=DIM,font=self.small)
        cv.create_text(x(0)-12,bottom+12,text="位" if binary else "字节",anchor="e",fill=DIM,font=self.small)
        pts=[]
        for i,val in enumerate(series):
            if a[i]!=b[i]:
                cv.create_rectangle(x(i)-self.dx*.48,top-4,x(i)+self.dx*.48,bottom+4,
                                    fill="#ffdfda",outline="",tags=("difference",))
            if binary and i:
                mid=(x(i)+x(i-1))/2
                pts.extend((mid,y(series[i-1]),mid,y(val)))
            pts.extend((x(i),y(val)))
        cv.create_line(*pts,fill=color,width=2,joinstyle="round",tags=(tag,"curve"+str(k)))
        for i,val in enumerate(series):
            xx,yy=x(i),y(val)
            if a[i]!=b[i] and side==1:
                cv.create_oval(xx-4,yy-4,xx+4,yy+4,fill="white",outline="")
                cv.create_line(xx-4,yy-4,xx+4,yy+4,fill=BAD,width=2,tags="mismatch")
                cv.create_line(xx-4,yy+4,xx+4,yy-4,fill=BAD,width=2,tags="mismatch")
            elif a[i]!=b[i] or (not binary and self.dx>=7 and bottom-top>=80):
                r=3 if a[i]!=b[i] else 1.8
                cv.create_oval(xx-r,yy-r,xx+r,yy+r,fill="white",outline=color,width=1.5)

    def unmark(self):
        self.cv.delete("cursor")
        self.info.config(text="记录  /  帧号",fg=DIM)
        self.heads[0].config(text="发送数据   ·   PRBS31 重建",fg=BLUE)
        self.heads[1].config(text="接收数据   ·   解调%s"%("（纠错前）" if self.key=="pre" else "（纠错后）"),fg=ORANGE)

    def hover(self,event):
        if not self.rows or not getattr(self,"scale",None) or self.render_id is not None:
            return
        k=int(self.cv.canvasy(event.y)//self.height)
        if 0<=k<len(self.scale) and self.scale[k]:
            for origin in self.origins:
                i=round((event.x-origin)/self.dx)
                if 0<=i<64:
                    self.mark(k,i)
                    return
        self.unmark()

    def mark(self,k,i):
        if not 0<=k<len(self.scale) or not self.scale[k]:
            return
        a,b,top,bottom=self.scale[k]
        self.cv.delete("cursor")
        pos=i+max(0,self.offset)+1
        mismatch=a[i]!=b[i]
        stage="纠错后" if self.key=="post" else "纠错前"
        self.info.config(text="第 %d %s  ·  %s"%(pos,"位" if self.offset>=0 else "字节",
                         "不符" if mismatch else "一致"),fg=BAD if mismatch else GOOD)
        for side,value in enumerate((a[i],b[i])):
            color=BAD if side and mismatch else (BLUE,ORANGE)[side]
            xx=self.origins[side]+i*self.dx
            yy=bottom-(bottom-top)*value/(1 if self.offset>=0 else 255)
            self.cv.create_line(xx,top-5,xx,bottom+5,fill=color,dash=(3,2),tags="cursor")
            self.cv.create_oval(xx-4,yy-4,xx+4,yy+4,fill=color,outline="white",width=1.5,tags="cursor")
            name=("发送数据（PRBS31 重建）","接收数据（%s）"%stage)[side]
            val=str(value) if self.offset>=0 else "%d    /    %s"%(value,format(value,"08b"))
            self.heads[side].config(text=name+"     "+val,fg=color)

    def locate(self):
        if not self.diff:
            return
        cursor=self.nextdiff%len(self.diff)
        k,pos=self.diff[cursor]
        self.mode.current(1+(pos-1)//64)
        self.changed()
        self.nextdiff=cursor+1
        self.draw()
        self.cv.yview_moveto(k/len(self.rows))
        self.mark(k,(pos-1)%64)

    def export(self):
        path=filedialog.asksaveasfilename(parent=self.parent,title="导出所选记录的全部载荷字节",
               initialfile="载荷对比_"+self.stage.get()+".csv",defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if path:
            try:
                write_csv(path,self.rows,self.key)
            except OSError as e:
                messagebox.showerror("导出失败",str(e),parent=self.parent)

