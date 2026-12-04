import struct
X = open(r"F:/GitHub/BruteForce/game/disc/default.xbe","rb").read()
base = struct.unpack_from('<I', X, 0x104)[0]
nsec, secaddr = struct.unpack_from('<II', X, 0x11C)
secs=[]
for i in range(nsec):
    o = secaddr-base + i*56
    flags, va, vsz, raw, rsz, nameaddr = struct.unpack_from('<6I', X, o)
    name = X[nameaddr-base: X.index(b'\0', nameaddr-base)].decode()
    secs.append((name, va, vsz, raw, rsz))
def rd(va, n):
    for name, sva, vsz, raw, rsz in secs:
        if sva <= va < sva+vsz:
            off = va-sva
            b = X[raw+off: raw+min(off+n, rsz)]
            return b + b'\0'*(n-len(b))
    raise KeyError(hex(va))
def u32(va): return struct.unpack('<I', rd(va,4))[0]
def cstr(va): b=rd(va,256); return b[:b.index(b'\0')]
