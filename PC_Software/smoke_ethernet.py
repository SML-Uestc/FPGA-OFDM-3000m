"""Drive the primary GUI against an isolated local UDP sender and a file."""
import tempfile,time,socket,threading,sys,traceback
import tkinter as tk
from tkinter import messagebox
from pathlib import Path
import numpy as np
import app,of10,stream_report as sr
base=Path(app.APP_DIR)
sample=(base/"仿真示例"/"xsim.of10").read_bytes()
original=of10.capture

def local_capture(folder,interface,stop,update,seconds):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    ready=threading.Event()
    def send():
        if not ready.wait(4): return
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            for i in range(0,len(sample),of10.SIZE):
                s.sendto(sample[i:i+of10.SIZE],("127.0.0.1",port))
    threading.Thread(target=send,daemon=True).start()
    return original(folder,"127.0.0.1",stop,lambda s:(ready.set(),update(s)),seconds,
                    port=port,multicast=False,source="127.0.0.1")

def simulate(root):
    root.attributes("-alpha",0.0)
    w=root.workspace
    root.geometry("1300x860+0+0")
    failures=[]
    def error(*args,**kw):
        failures.append(args)
        if len(args)==3:traceback.print_exception(*args)
        root.quit()
    root.report_callback_exception=messagebox.showerror=messagebox.showinfo=error
    def pause(fn):
        root.after(350,fn)
    def begin():
        print("GUI",root.title(),w.controls.winfo_height(),w.tv.winfo_height(),w.reportbtn.winfo_width())
        assert w.tv.winfo_height()>180 and w.start.winfo_width()>55
        w.out.set(str(dest))
        w.v.set("5")
        w.ma.set("220")
        w.tx.set("1000")
        w.rx.set("2500.25")
        w.seconds.set('0')
        w.start.invoke()
        root.after(750,w.stop.invoke)
        pause(check)
    def check():
        if w.active:
            pause(check)
            return
        assert w.result,w.txt.get("1.0","end")
        s=w.result
        print("RESULT",s["frames"],s["accepted"],s["post_errors"],s["result_dir"])
        print("CARDS", [item[2].cget("text") for item in w.cards])
        for option,key in [(0,'upper'),(1,'pre_upper'),(0,'upper')]:
            w.conf_mode.current(option)
            w.confidence()
            values=[lb.cget('text') for lb in w.limits]
            print("Confidence limits",key,values)
            assert values==[app.sci_sup(s[key+str(a)],4) for a in (95,99)]
        assert (Path(s["result_dir"])/'误码率置信上界.csv').is_file()
        assert len(w.tv.get_children())==min(200,s['frames'])
        assert s['power_mw']==1100 and s['end_to_end_us']==1500.25
        assert s['frames']==s['accepted']==3
        assert next(dest.glob('*.of10')).read_bytes()==sample
        w.filter.current(1)
        w.filter_rows()
        assert not w.tv.get_children()
        w.target.insert(0,str(s["frames"]))
        w.jump()
        assert w.chart_index==s["frames"]-1
        w.nb.select(1)
        pause(star)
    def star():
        assert len(w.cloud.cv.find_all())>100
        w.nb.select(2)
        pause(freq)
    def freq():
        assert len(w.spectrum.cv.find_all())>10 and len(w.sub.cv.find_all())>5
        w.nb.select(3)
        pause(cube)
    def cube():
        assert len(w.three[0].rows)==2
        assert all(len(o.cv.find_all())>150 for o in w.three)
        w.view(0,0)
        w.group.set("全部帧");w.scope()
        pause(allframes)
    def allframes():
        assert len(w.three[1].rows)==min(48,2*w.result["frames"])
        assert w.three[0].az==0
        w.toggle()
        w.toggle()
        w.nb.select(0)
        root.geometry("1050x675")
        pause(small)
    def small():
        print("MIN",w.tv.winfo_height(),w.reportbtn.winfo_width(),w.start.winfo_width(),w.decode.winfo_width())
        assert w.tv.winfo_height()>70 and w.reportbtn.winfo_width()>=60
        assert w.nb.tab(4,"text")=="日志" and w.nb.tab(5,"text")=="数据对比"
        w.nb.select(5)
        pause(compare)
    def compare():
        from types import SimpleNamespace
        panel=w.compare
        assert panel.text.get()=="1,2,3"
        cv=panel.cv
        if not cv.find_all() or panel.render_id is not None:
            pause(compare)
            return
        left,right=cv.find_withtag("sent"),cv.find_withtag("received")
        assert len(left)==len(right)==3
        for m,n in zip(left,right):
            tx,rx=cv.coords(m),cv.coords(n)
            assert len(tx)==len(rx)==128 and tx[1::2]==rx[1::2]
            assert max(tx[::2])<min(rx[::2])
        for origin in panel.origins:
            panel.hover(SimpleNamespace(x=round(origin+31*panel.dx),y=45))
            assert "第 32 字节" in panel.info.cget("text")
            assert len(cv.find_withtag("cursor"))==4
        panel.mode.current(8)
        panel.changed()
        panel.draw()
        panel.hover(SimpleNamespace(x=round(panel.origins[1]+63*panel.dx),y=45))
        assert "第 512 位" in panel.info.cget("text")
        print("PASS left/right charts, matched axes and synchronized byte and bit cursors")
        w.open_ila()
        w.ila.withdraw()
        assert "ILA" in w.ila.title()
        w.ila.destroy()
        root.quit()
    root.update_idletasks()
    root.deiconify()
    root.update()
    print(root.winfo_geometry(),root.state())
    pause(begin)
    root.after(40000,lambda:error('timeout'))
    loop(root)
    root.destroy()
    assert not failures,failures

if __name__=='__main__':
    loop=tk.Tk.mainloop
    tk.Tk.mainloop=simulate
    of10.capture=local_capture
    with tempfile.TemporaryDirectory() as tmp:
        dest=Path(tmp)
        sys.argv=['app.py']
        app.main()
    print("PASS main GUI, table filter and navigation, both 3D planes, charts and legacy ILA")

