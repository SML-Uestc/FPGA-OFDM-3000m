import binascii, random
from pathlib import Path
rng = random.Random(20261223)
def encode(word):
    out = [0]*41
    it = iter(map(int,word))
    for i in range(1,41):
        if i & (i-1): out[i-1] = next(it)
    for p in [1,2,4,8,16,32]:
        out[p-1] = sum(v for j,v in enumerate(out,1) if j&p)%2
    out[-1] = sum(out)%2
    return out
for mode,n in [('crc',78),('fec',64)]:
    with open(mode+'_in.mem','w') as pin, open(mode+'_out.mem','w') as pout:
        for j in range(32):
            data = bytes([0 if j==0 else 255 if j==1 else rng.randrange(256) for _ in range(n)])
            raw = ((0xfffc+j)&0xffff).to_bytes(2,'big')+data
            pkt = raw + binascii.crc_hqx(raw,0xffff).to_bytes(2,'big')
            bits = ''.join(format(b,'08b') for b in pkt)
            print(bits[16:-16],file=pin)
            if mode=='fec':
                code = [encode(bits[i:i+34]) for i in range(0,544,34)]
                bits = ''.join(str(x) for col in zip(*code) for x in col)
            assert len(bits)==656
            print(bits,file=pout)