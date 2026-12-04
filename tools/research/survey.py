import bf, struct, collections, sys, glob, os, numpy as np
from bf import L
STRIDE={'#e90647a9':32,'#1fe75072':24,'#13d18cfc':32,'#e7fd942a':32,'#ef44f398':32}
def walk(e):
    yield e
    for c in e.children: yield from walk(c)
def A(e): return {L(k):v for k,v in e.attributes}
stats=collections.Counter(); problems=[]
bundles=[os.path.basename(p)[:-4] for p in glob.glob(bf.DATA+'*.tgz')]
for b in sorted(bundles):
    ms = bf.members(b)
    for name,data in ms.items():
        base=name.rsplit('/',1)[-1]
        if not (base.startswith('objects-') and base.endswith('.xmb')) or not data: continue
        D=bf.parse_document(data, bf.schemas())
        lib=[e for e in walk(D.root) if L(e.name)=='mesh-library'][0]; la=A(lib)
        ivd=ms[name.rsplit('/',1)[0]+'/'+la['data-file']]
        for r in walk(lib):
            if L(r.name)!='batch' and L(r.name)!='#fde50e9f': continue
            a=A(r); vt=L(a['vertex-type'].hash); pr=L(a['#1a7eec9f'].hash)
            stats[(vt,pr)]+=1
            n=a['#0fdf830e']&0xffff; io=a['#fbb881da']; vo=a['#0cdffa25']; nv=a['#0c368bc2']
            st=STRIDE.get(vt)
            if st is None: problems.append((b,'unknown vt',vt)); continue
            if io+2*n>la['#085e25da']: problems.append((b,'idx past index area',io,n))
            import pb; idx=pb.indices(ivd,io,a["#0fdf830e"])
            if len(idx)!=n: problems.append((b,"pb short",len(idx),n))
            if pr=='#0e7ab726' and n%3: problems.append((b,'list not /3',n))
            mx=int(idx.max())+1 if n else 0
            if mx>nv: stats['maxidx>numv']+=1
            if vo+mx*st>len(ivd): problems.append((b,'verts past end',vo,mx,st,len(ivd)))
            stats['batches']+=1
print(stats); print(len(problems)); print(problems[:20])
