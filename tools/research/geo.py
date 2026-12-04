import bf, struct
from bf import L
def walk(e):
    yield e
    for c in e.children: yield from walk(c)
def attrs(e): return {L(k):v for k,v in e.attributes}
def ranges(bundle, objset=None):
    objset = objset or bundle
    D = bf.doc(bundle, f'{bundle}/objects-{objset}.xmb')
    out=[]
    for mesh in walk(D.root):
        if L(mesh.name)!='mesh' or not any(L(c.name)=='#01283274' for c in mesh.children): continue
        mname = attrs(mesh).get('name')
        for gs in walk(mesh):
            if L(gs.name)!='geoset': continue
            ga = attrs(gs)
            for r in walk(gs):
                if L(r.name)=='#fde50e9f':
                    a=attrs(r); a['mesh']=L(mname.hash); a['material']=L(ga['material-name'].hash)
                    a['vt']=L(a['vertex-type'].hash); a['prim']=L(a['#1a7eec9f'].hash)
                    out.append(a)
    return D, out
