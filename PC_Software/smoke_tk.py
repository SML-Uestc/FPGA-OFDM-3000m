import sys, os, tkinter as tk, tkinter.ttk as ttk, tkinter.messagebox as msg, traceback
from pathlib import Path
import app
import tempfile
loop=tk.Tk.mainloop
failures=[]
def widgets(w):
    yield w
    for x in w.winfo_children():
        yield from widgets(x)
def checkloop(root):
    root.withdraw()
    def fail(*args):
        failures.append(str(args))
        root.quit()
    msg.showwarning=msg.showerror=fail
    def exception(*args):
        traceback.print_exception(*args)
        fail(*args)
    root.report_callback_exception=exception
    ws=list(widgets(root))
    tv=next(w for w in ws if isinstance(w,ttk.Treeview))
    log=next(w for w in ws if isinstance(w,tk.Text))
    btn=next(w for w in ws if isinstance(w,ttk.Button) and '开始批量' in w.cget('text'))
    def check():
        if len(tv.get_children())<2 or '逐帧统计' not in log.get('1.0','end'):
            root.after(100,check)
            return
        vals=[tv.item(t,'values') for t in tv.get_children()]
        print('GUI_TEST',root.title(),vals)
        assert vals[0][1]=='6' and vals[1][1]=='1'
        assert all(v[-1]=='通过' for v in vals)
        assert '仿真示例' in log.get('1.0','end')
        assert len(list(Path(temp).glob('*.csv')))==2
        assert not list(Path(temp).glob('*.html'))
        charts=next(w for w in ws if isinstance(w,ttk.Notebook))
        assert charts.tab(5,'text').strip()=='数据对比'
        charts.select(5)
        root.attributes('-alpha',0.0)
        root.deiconify()
        def compare():
            page=root.nametowidget(charts.tabs()[5])
            graph=next(w for w in widgets(page) if isinstance(w,tk.Canvas))
            if not graph.find_all():
                root.after(100,compare)
                return
            assert len(graph.find_withtag('sent'))==len(graph.find_withtag('received'))==2
            assert not graph.find_withtag('mismatch')
            print('PASS ILA TX/RX plots')
            root.quit()
        root.after(400,compare)
    def start():
        next(w for w in ws if isinstance(w,ttk.Button) and w.cget('text')=='载入仿真示例').invoke()
        next(w for w in ws if isinstance(w,ttk.Checkbutton) and 'HTML' in w.cget('text')).invoke()
        btn.invoke()
        root.after(200,check)
    root.after(200,start)
    root.after(15000,lambda:fail('timeout',log.get('1.0','end')))
    loop(root)
    root.destroy()
tk.Tk.mainloop=checkloop
with tempfile.TemporaryDirectory() as temp:
    sys.argv=['app.py','--ila','--out',temp]
    app.main()
assert not failures, failures
print("PASS Tk full flow")
