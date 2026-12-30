"""Independent, ideal DAC loopback for the default encoded TX. Python 3 + numpy."""
from pathlib import Path
import numpy as np
import binascii

here = Path.cwd()
D = [i-1 for i in range(1,41) if i & (i-1)]
P = [0,1,3,7,15,31]
def check_word(w):
    # Parity checks use the original position indices, independently of RTL.
    return [int(sum(int(w[i-1]) for i in range(1,41) if i & (1<<j)))%2 for j in range(6)] + [int(w.sum())%2]

def reference(seq):
    # Independent bit recurrence. First 31 outputs are the seed, MSB first.
    bits = [int(c) for c in format(0x7fff0000 | seq, '031b')]
    for i in range(31, 1024 + 512):
        bits.append(bits[i-31] ^ bits[i-28])
    data = seq.to_bytes(2,'big') + np.packbits(bits[1024:]).tobytes()
    crc = binascii.crc_hqx(data,0xffff)
    raw = data + crc.to_bytes(2,'big')
    rows = np.zeros((16,41),dtype=np.uint8)
    rows[:,D] = np.unpackbits(np.frombuffer(raw,dtype='uint8')).reshape(16,34)
    for row in rows:
        row[P] = check_word(row)[:6]
        row[40] = int(row.sum())%2
    return rows.T.flatten(), raw

def main():
    assert binascii.crc_hqx(b'123456789',0xffff)==0x29b1
    pre = np.array([min(255,256-((int(s,16)+128)%256)) for s in (here/'preamble_data_band_10to99_pre250.txt').read_text().split()])
    frames = np.loadtxt(str(here/'da_out_sim_real_ip.txt'),dtype=int).reshape(-1,1551)
    lines = (here/'mapper_bits.txt').read_text().splitlines()
    assert len(frames)==len(lines)==8 and len(pre)==250
    assert (frames[:,:250]==pre).all() and (frames[:,1402:]==128).all()
    pilots = np.array([10,19,28,45,63,80,98])
    bins = np.setdiff1d(np.arange(10,99),pilots)
    levels = np.array([-61,-20,61,20])
    for i,frame in enumerate(frames):
        expected, raw = reference(i)
        bits = np.array(list(lines[i]),dtype=np.uint8)
        assert np.array_equal(bits,expected),('TX bits',i,np.flatnonzero(bits!=expected)[:10])
        pair = frame[250:1402].reshape(2,576)
        assert (pair[:,:64]==pair[:,-64:]).all()
        f = np.fft.rfft(128-pair[:,64:])
        gain = (f[:,pilots]/(127+127j)).mean(axis=1)
        z = f[:,bins]/gain[:,None]
        labels = 4*abs(z.real[:,:,None]-levels).argmin(2)+abs(z.imag[:,:,None]-levels).argmin(2)
        rx = ((labels.flatten()[:,None]>>np.arange(3,-1,-1))&1).flatten()
        assert np.array_equal(rx,expected),('DAC mismatch',i,np.count_nonzero(rx!=expected))
        rows = rx.reshape(41,16).T
        assert not any(any(check_word(w)) for w in rows)
        packet = np.packbits(rows[:,D].flatten()).tobytes()
        assert binascii.crc_hqx(packet,0xffff)==0 and packet==raw
        print('frame %04x  CRC %s  payload 64 bytes  raw bit errors 0' % (i,packet[-2:].hex()))
    print('DAC_LOOPBACK_PASS frames=%d samples=%d labels=%d bits=%d' % (len(frames),frames.size,len(frames)*164,len(frames)*656))
if __name__=='__main__':
    main()