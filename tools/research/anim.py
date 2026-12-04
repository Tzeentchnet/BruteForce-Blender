import bf, numpy as np
from chars import L, A, walk
def load(bundle, setname):
    ms=bf.members(bundle); k=[x for x in ms if f'/animations-{setname}.xmb' in x][0]
    D=bf.doc(bundle,k); C=ms[k.replace('.xmb','.chnl')]
    chan={}
    for e in walk(D.root):
        if L(e.name)=='channel':
            a=A(e.children[0]); chan[a['name'].hash]=a
    sets={}
    for s in walk(D.root):
        if L(s.name)!='archetype-set': continue
        motions=[]
        for m in s.children:
            if L(m.name)!='archetype': continue
            ma=A(m.children[0]); tg=[]
            for t in m.children:
                if L(t.name)=='target': tg.append(A(t.children[0]))
            motions.append((ma,tg))
        sets[L(A(s.children[0])['name'].hash)]=motions
    return chan, sets, C
def decode(chan, C):
    raw=C[chan['offset']:chan['offset']+chan['size']]; n=chan['num-frames']
    keyed = L(chan['frame-type'].hash)=='#00ad833c'
    dt=L(chan['data-type'].hash)
    vs={'#06677bcb':6,'#f36d8810':12,'#06901441':18}.get(dt)
    if vs is None: return None
    st=vs+(4 if keyed else 0)
    b=np.frombuffer(raw,np.uint8,st*n).reshape(n,st)
    if keyed: times=b[:,:4].copy().view('<f4')[:,0]; vals=b[:,4:]
    else: times=np.arange(n)*(chan.get('#f63f0f49') or 1/30.); vals=b
    out={'t':times}
    if dt=='#06677bcb': out['q']=vals.copy().view('<i2').astype(float)/32767
    if dt=='#f36d8810': out['p']=vals.copy().view('<f4')
    if dt=='#06901441': out['p']=vals[:,:12].copy().view('<f4'); out['q']=vals[:,12:18].copy().view('<i2').astype(float)/32767
    return out
