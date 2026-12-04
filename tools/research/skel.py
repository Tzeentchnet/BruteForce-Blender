import numpy as np, chars
from chars import L, A, child, walk
def q2m(q):  # q = (w,x,y,z)
    w,x,y,z=q
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],[2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],[2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])
def m2q(m):
    t=np.trace(m)
    if t>0:
        s=np.sqrt(t+1)*2; return np.array([0.25*s,(m[2,1]-m[1,2])/s,(m[0,2]-m[2,0])/s,(m[1,0]-m[0,1])/s])
    i=np.argmax(np.diag(m))
    if i==0:
        s=np.sqrt(1+m[0,0]-m[1,1]-m[2,2])*2; return np.array([(m[2,1]-m[1,2])/s,0.25*s,(m[0,1]+m[1,0])/s,(m[0,2]+m[2,0])/s])
    if i==1:
        s=np.sqrt(1+m[1,1]-m[0,0]-m[2,2])*2; return np.array([(m[0,2]-m[2,0])/s,(m[0,1]+m[1,0])/s,0.25*s,(m[1,2]+m[2,1])/s])
    s=np.sqrt(1+m[2,2]-m[0,0]-m[1,1])*2; return np.array([(m[1,0]-m[0,1])/s,(m[0,2]+m[2,0])/s,(m[1,2]+m[2,1])/s,0.25*s])
def skeleton(bundle, objset, name):
    arch=chars.archetypes(bundle, objset); ch=arch[name]
    parts=[(L(A(p)['part-name'].hash), L(A(p)['archetype-name'].hash)) for p in child(ch,'#e487418a').children]
    idx={pn:i for i,(pn,_) in enumerate(parts)}
    G=[]
    for pn,an in parts:
        m=child(arch[an],'#e4b822af')
        if m is None: G.append(np.eye(4)); continue
        M=np.array(m.value).reshape(4,3); R=M[:3]; t=M[3]
        g=np.eye(4); g[:3,:3]=R.T; g[:3,3]=-t@R; G.append(g)
    parent=[-1]*len(parts); joint={}
    for j in child(ch,'#1dc52ccb').children:
        a=A(j); pa=L(a['parent-part'].hash); cp=L(a['child-part'].hash)
        jd=j.children[0]; vals={L(c.name):c.value for c in jd.children}
        parent[idx[cp]]=idx[pa]; joint[idx[cp]]=(vals, L(A(jd)['type'].hash))
    return parts, idx, np.array(G), parent, joint
