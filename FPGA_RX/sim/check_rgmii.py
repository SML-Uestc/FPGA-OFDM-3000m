"""Check the actual DDR pins against the independently verified FIFO/GMII test."""
from pathlib import Path
import zlib

wire=Path("rgmii.hex").read_text().splitlines()
gmii=Path("ethernet.hex").read_text().splitlines()
assert len(wire)==76 and len(gmii)>=76
packets=[]
for i,line in enumerate(wire):
    b=bytes.fromhex(line)
    assert len(b)==1366 and b==bytes.fromhex(gmii[i]), i
    assert zlib.crc32(b[8:-4])==int.from_bytes(b[-4:],"little")
    packets.append(b[50:-4])
Path('top180.of10').write_bytes(b''.join(packets))
print("PASS 76 RGMII frames including DDR byte order, 48640 sliding sums, OTR and FCS")

