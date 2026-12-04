import struct, numpy as np
def indices(ivd, offset, packed_count):
    n = packed_count & 0xFFFF; pb = packed_count >> 16
    if not pb:
        return np.frombuffer(ivd, dtype='<u2', count=n, offset=offset).astype(np.int64)
    words = np.frombuffer(ivd, dtype='<u4', count=pb//4, offset=offset)
    out=[]; i=0
    while i < len(words):
        h=int(words[i]); i+=1
        cnt=(h>>18)&0x7FF; method=h&0x1FFC
        data=words[i:i+cnt]; i+=cnt
        if method==0x1800:
            out.append(data.view('<u2').astype(np.int64))
        elif method==0x1808:
            out.append(data.astype(np.int64))
    idx=np.concatenate(out) if out else np.zeros(0,np.int64)
    return idx[:n]
