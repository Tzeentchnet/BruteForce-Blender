import numpy as np, pb
def np3(u):
    u=u.astype(np.int64)
    x=((u&0x7ff)^0x400)-0x400; y=(((u>>11)&0x7ff)^0x400)-0x400; z=(((u>>22)&0x3ff)^0x200)-0x200
    n=np.c_[x/1023.0,y/1023.0,z/511.0]; return n/np.maximum(np.linalg.norm(n,axis=1,keepdims=True),1e-9)
def tris(idx, strip):
    if not strip: return idx[:len(idx)//3*3].reshape(-1,3)
    t=[]
    for i in range(len(idx)-2):
        a,b,c=idx[i],idx[i+1],idx[i+2]
        if a==b or b==c or a==c: continue
        t.append((a,b,c) if i%2==0 else (b,a,c))
    return np.array(t,dtype=np.int64).reshape(-1,3)
def verts(ivd, off, count, vt):
    st = 24 if vt=='#1fe75072' else 32
    raw=np.frombuffer(ivd,dtype=np.uint8,count=st*count,offset=off).reshape(count,st)
    if vt=='#ef44f398':
        s=raw[:,0:4].copy().view('<i2'); f=raw[:,8:24].copy().view('<f4')
        pos=None; h=np.abs(s[:,1])/16.0
        return dict(raw=raw, height=h, uv=f[:,0:2], uv2=f[:,2:4], normal=np3(raw[:,4:8].copy().view('<u4')[:,0]))
    f=raw[:,0:24].copy().view('<f4')
    d=dict(raw=raw,pos=f[:,0:3].astype(float), normal=np3(raw[:,12:16].copy().view('<u4')[:,0]), uv=f[:,4:6])
    if vt in ('#13d18cfc',): d['weights']=raw[:,24:28]/255.0; d['bones']=raw[:,28:32]
    return d
