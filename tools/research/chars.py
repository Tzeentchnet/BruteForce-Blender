import bf, numpy as np, geo, pb, vtx
from bf import L
def walk(e):
    yield e
    for c in e.children: yield from walk(c)
def A(e): return {L(k):v for k,v in e.attributes}
def archetypes(bundle, objset):
    D=bf.doc(bundle,f'{bundle}/objects-{objset}.xmb'); arch={}
    for e in walk(D.root):
        if L(e.name)=='archetype': arch[L(A(e)['name'].hash)]=e
    return arch
def child(e, nm): 
    for c in e.children:
        if L(c.name)==nm: return c
