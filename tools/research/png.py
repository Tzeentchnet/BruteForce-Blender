import zlib, struct, numpy as np
def save(path, rgba):
    a=(np.clip(rgba,0,1)*255+0.5).astype(np.uint8); h,w,_=a.shape
    raw=b''.join(b'\0'+a[y].tobytes() for y in range(h))
    def ch(t,d): return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
    open(path,'wb').write(b'\x89PNG\r\n\x1a\n'+ch(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6,0,0,0))+ch(b'IDAT',zlib.compress(raw,6))+ch(b'IEND',b''))
def sheet(imgs, cell=128, cols=8):
    rows=(len(imgs)+cols-1)//cols; out=np.zeros((rows*cell, cols*cell,4),np.float32); out[...,3]=1
    for i,im in enumerate(imgs):
        h,w,_=im.shape; ys=(np.arange(cell)*h//cell); xs=(np.arange(cell)*w//cell)
        r,c=divmod(i,cols); t=im[ys][:,xs].copy(); t[...,:3]=t[...,:3]*t[...,3:4]+0.25*(1-t[...,3:4]); t[...,3]=1
        out[r*cell:(r+1)*cell, c*cell:(c+1)*cell]=t
    return out
