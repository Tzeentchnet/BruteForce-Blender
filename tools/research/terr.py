import bf, numpy as np, glob, os
from bf import L
def walk(e):
    yield e
    for c in e.children: yield from walk(c)
def A(e): return {L(k):v for k,v in e.attributes}
def terrain_info(bundle):
    ms=bf.members(bundle)
    lvl=[k for k in ms if '/levels-' in k and k.endswith('.xmb') and ms[k]]
    if not lvl: return None
    lv=bf.doc(bundle,lvl[0])
    ters=[e for e in walk(lv.root) if L(e.name)=='terrain']
    if not ters: return None
    ta=A(ters[0]); mesh=ta['mesh-name'].hash
    objs=[k for k in ms if '/objects-' in k and k.endswith('.xmb') and ms[k]]
    geos=[]
    for ok in objs:
        D=bf.doc(bundle,ok); ivd=ms[ok.replace('.xmb','.ivd')]
        for m in walk(D.root):
            if L(m.name)=='mesh' and A(m).get('name') and A(m)['name'].hash==mesh:
                for g in walk(m):
                    if L(g.name)=='batch' or L(g.name)=='#fde50e9f':
                        a=A(g); geos.append((a['#0cdffa25'], a['#0c368bc2'], ivd))
    return lv, ta, geos
