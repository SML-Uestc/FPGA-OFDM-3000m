"""Use the first three XSim transmitter frames. No hardware or third-party packages needed."""
import sys,struct,zlib
from pathlib import Path
def samples():
    values=[int(x) for x in Path('dac.txt').read_text().split()]
    assert len(values)>=3*1551
    x=[512]*1537+[512+3*(v-128) for v in values[:3*1551] for _ in range(50)]
    x.extend([(17*j+53)%1024 for j in range(360000-len(x))])
    assert min(x)>=0 and max(x)<=1023
    return x

x=samples()
if '--prepare' in sys.argv:
    Path('adc.mem').write_text(''.join('%03x\n'%v for v in x))
    sys.exit(0)

packets=[]
last=-640
drops=0
for i,line in enumerate(Path('ethernet.hex').read_text().splitlines()):
    b=bytes.fromhex(line)
    assert len(b)==1366 and b[:8]==bytes.fromhex('55'*7+'d5')
    assert b[8:22]==bytes.fromhex('01005e7f1e010252434144010800')
    assert zlib.crc32(b[8:-4])==int.from_bytes(b[-4:],'little')
    assert sum(struct.unpack('>10H',b[22:42]))%65535==0
    assert b[34:42]==bytes([192,168,1,10,239,255,30,1])
    assert struct.unpack('>4H',b[42:50])==(5001,5001,1320,0)
    pkt=b[50:-4]
    magic,ver,flags,n,seq,base,lost,otr,rate=struct.unpack('>4sBBHIQIII',pkt[:32])
    assert (magic,ver,flags,n,seq,rate)==(b'OF10',1,0,640,i,10000000)
    assert base==640*i+lost and base>=last+640
    assert lost>=drops and lost%640==0
    assert otr==sum(t<=5*(base+639)+48 for t in [31,41000,300000])
    words=struct.unpack('>640H',pkt[32:])
    assert all(w==sum(x[5*j:5*j+49]) for j,w in enumerate(words,base)),i
    packets.append(pkt)
    last=base
    drops=lost
assert len(packets)>90 and drops>0
Path('xsim.of10').write_bytes(b''.join(packets))
print("PASS packets=%d sum_checks=%d dropped_samples=%d IP UDP FCS OTR sequence recovery"%(len(packets),len(packets)*640,drops))
