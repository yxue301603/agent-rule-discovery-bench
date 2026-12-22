"""Transport fixture with no access to the instance ID or raw objective."""
import hashlib
import struct
import sys

def main():
    fin=sys.stdin.buffer
    fout=sys.stdout.buffer
    n,count=struct.unpack("!II",fin.read(8))
    h=hashlib.sha256()
    for k in range(count):
        fout.write((k<<(-n%8)).to_bytes((n+7)//8,"big"))
        fout.flush()
        observed=fin.read(8)
        assert len(observed)==8
        h.update(observed)
    fout.write(h.digest())

if __name__=="__main__": main()
