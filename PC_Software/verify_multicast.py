"""Exercise multicast subscription on localhost only. IP TTL=0, egress loopback."""
import socket
import tempfile
import time
import threading
from pathlib import Path
import of10
import offline

def main():
    data=(Path(__file__).parent/'仿真示例'/'xsim.of10').read_bytes()
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as folder:
        ready=threading.Event()
        done=threading.Event()
        result=[]
        def record():
            result.append(of10.capture(folder,'127.0.0.1',done,lambda v:ready.set(),
                                       port=port,source='127.0.0.1'))
        worker=threading.Thread(target=record,daemon=True)
        worker.start()
        assert ready.wait(3)
        try:
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as tx:
                tx.bind(('127.0.0.1',0))
                tx.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton('127.0.0.1'))
                tx.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,0)
                tx.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_LOOP,1)
                for j in range(0,len(data),of10.SIZE):
                    tx.sendto(data[j:j+of10.SIZE],(of10.GROUP,port))
            time.sleep(.4)
        finally:
            done.set()
            worker.join(4)
        assert result and Path(result[0]["path"]).read_bytes()==data
        s=offline.analyse(result[0]["path"],folder)
        assert s["accepted"]==3 and s["missing"]==0 and s["fpga_dropped"]==5760
        print("PASS 103 local multicast datagrams, 3 frames, 1 simulated FIFO gap")

if __name__=="__main__":
    main()
