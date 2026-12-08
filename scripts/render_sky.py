"""Render the app's background: a ray-traced black hole with nebulae and stars.

Usage: python3 -I scripts/render_sky.py 2400 1500 frontend/app/singularity-sky.webp 1.5
       (width, height, output, supersampling). Needs numpy and Pillow.
Nebula shapes and star colours are ported from VynnLockwood/cosmic-webs.
"""
import numpy as np, sys, time
from PIL import Image, ImageFilter
OW,OH=(int(sys.argv[1]),int(sys.argv[2])); SS=float(sys.argv[4]); W,H=int(OW*SS),int(OH*SS); F=np.float32
fr=lambda x:x-np.floor(x)
def hsh(p):
    p=fr(p*F(.3183099)+F(.1))*F(17)
    return fr(p[...,0]*p[...,1]*p[...,2]*(p[...,0]+p[...,1]+p[...,2]))
def noise(x):
    i=np.floor(x); f=x-i; f=f*f*(3-2*f)
    c=lambda a,b,d:hsh(i+np.array([a,b,d],F))
    mx=lambda a,b,t:a+(b-a)*t
    return mx(mx(mx(c(0,0,0),c(1,0,0),f[:,0]),mx(c(0,1,0),c(1,1,0),f[:,0]),f[:,1]),mx(mx(c(0,0,1),c(1,0,1),f[:,0]),mx(c(0,1,1),c(1,1,1),f[:,0]),f[:,1]),f[:,2])
def fbm(p):
    a=.5;s=0
    for _ in range(5): s=s+a*noise(p); p=p*F(2.03)+np.array([7.1,3.7,1.3],F); a*=.5
    return s
def ridged(p):
    a=.5;s=0;w=1
    for _ in range(6):
        n=(1-np.abs(2*noise(p)-1))**2; s=s+a*n*w; w=np.clip(n*1.6,0,1); p=p*F(2.07)+np.array([3.1,1.7,5.3],F); a*=.5
    return s
def ss(a,b,x):
    t=np.clip((x-a)/(b-a),0,1); return t*t*(3-2*t)
def nebula(col,d,c,radius,seed,k=1.0):
    c=np.array(c,F); c/=np.linalg.norm(c)
    t=np.arccos(np.clip(d@c,-1,1))/radius; m=t<1.8
    if not m.any(): return
    t=t[m]; s=np.array([seed,seed*1.7,seed*2.3],F)
    p=(d[m]-c)/F(radius)*F(1.7)
    p=p+(np.stack([fbm(p*F(1.3)+s),fbm(p*F(1.3)+s+F(7.1)),fbm(p*F(1.3)+s+F(13.7))],1)-.5)*F(1.4)
    fil=ridged(p*F(1.6)+s); body=ss(.95,.12,t); halo=ss(1.8,.6,t); core=ss(.6,0,t)
    red=np.array([.80,.14,.08],F); orange=np.array([1,.40,.10],F); amber=np.array([1,.62,.28],F); cyan=np.array([.20,.62,1],F)
    u=ss(.2,.6,fil)[:,None]
    v=(red+(orange-red)*u)*(fil*fil*body*1.9)[:,None]+amber*(fil**4*body*.75)[:,None]
    v+=cyan*(core*core*(.35+.65*fbm(p*F(2)+s))*.7)[:,None]+red*(halo*fil*.07)[:,None]
    col[m]+=v*F(k)
def stars(col,d,scale,density,bright):
    q=d*F(scale); cell=np.floor(q); h=hsh(cell+F(11.3)); m=h>1-density
    if not m.any(): return
    c=cell[m]; off=np.stack([hsh(c+F(1.7)),hsh(c+F(5.1)),hsh(c+F(9.2))],1)*.6+.2
    r=np.linalg.norm(q[m]-c-off,axis=1)
    mag=hsh(c+F(3.3))**3.2
    a=ss(.22,0,r)**1.5*(.25+.75*mag)*bright
    pal=np.array([[.66,.78,1],[.96,.97,1],[1,.95,.78],[1,.80,.55],[1,.58,.38]],F)
    idx=np.searchsorted([.18,.58,.82,.93],hsh(c+F(7.7)))
    col[m]+=pal[idx]*a[:,None]
def sky(d):
    col=np.tile(np.array([.0016,.0022,.0045],F),(len(d),1))
    haze=fbm(d*F(1.6)+np.array([3.7,1.9,8.2],F))
    col+=np.array([.05,.06,.14],F)*(ss(.40,.85,haze)*.35)[:,None]
    def at(x,y):  # direction seen at screen position x,y in 0..1
        return tuple(fwd+(x-.5-.17)*2*tanf*r2+(.5-y+.04)*2*tanf*.625*u2)
    nebula(col,d,at(.12,.14),.30,3.7,.9)
    nebula(col,d,at(.97,.90),.22,8.2,.75)
    nebula(col,d,at(.20,.92),.17,5.5,.55)
    stars(col,d,430,.03,1.5); stars(col,d,210,.014,2.2); stars(col,d,80,.006,3.6)
    return col

# camera: slightly above the disk, rolled; the hole sits right of centre
dist=26.0; inc=np.radians(7.5); roll=np.radians(-17)
cam=np.array([0,dist*np.sin(inc),dist*np.cos(inc)],F)
fwd=-cam/np.linalg.norm(cam); right=np.cross(fwd,[0,1,0]); right=right/np.linalg.norm(right); up=np.cross(right,fwd)
r2=right*np.cos(roll)+up*np.sin(roll); u2=up*np.cos(roll)-right*np.sin(roll)
tanf=np.tan(np.radians(58)/2)
def trace(y0,y1):
    ys,xs=np.mgrid[y0:y1,0:W].astype(F)
    sx=((xs+.5)/W-.5-.17)*2*tanf; sy=(.5-(ys+.5)/H+.04)*2*tanf*H/W
    v=(fwd+sx.reshape(-1,1)*r2+sy.reshape(-1,1)*u2).astype(F); v/=np.linalg.norm(v,axis=1,keepdims=True)
    n=len(v); p=np.tile(cam,(n,1)); h2=(np.cross(p,v)**2).sum(1)
    col=np.zeros((n,3),F); trans=np.ones(n,F); alive=np.arange(n); out=v.copy(); escaped=np.zeros(n,bool)
    for step in range(700):
        if not len(alive): break
        pa=p[alive]; va=v[alive]; r=np.linalg.norm(pa,axis=1)
        dt=np.clip(.09*(r-.9),.025,1.6).astype(F)[:,None]
        acc=lambda q: -1.5*h2[alive][:,None]*q/(np.linalg.norm(q,axis=1)[:,None]**5)
        vh=va+acc(pa)*dt*.5; pn=pa+vh*dt; vn=(vh+acc(pn)*dt*.5).astype(F)
        cross=(pa[:,1]*pn[:,1])<0
        if cross.any():
            i=np.where(cross)[0]; f=pa[i,1]/(pa[i,1]-pn[i,1]); q=pa[i]+(pn[i]-pa[i])*f[:,None]
            rr=np.hypot(q[:,0],q[:,2]); m=(rr>2.7)&(rr<13)
            if m.any():
                i=i[m]; q=q[m]; rr=rr[m]; ids=alive[i]
                ang=np.arctan2(q[:,2],q[:,0]); sw=ang+7.0/np.sqrt(rr)
                streak=fbm(np.stack([rr*3.2,np.cos(sw)*2.4,np.sin(sw)*2.4],1).astype(F))
                fine=noise(np.stack([rr*11,np.cos(sw)*5,np.sin(sw)*5],1).astype(F))
                tex=np.clip((streak-.25)*2.1,0,1.4)*(.55+.9*fine)
                edge=ss(2.7,3.3,rr)*ss(13,7,rr)
                # Doppler beaming: the side moving toward the camera is brighter
                tang=np.stack([-q[:,2],np.zeros_like(rr),q[:,0]],1)/rr[:,None]
                beta=np.sqrt(.5/np.maximum(rr-1,1.5))
                los=-vn[i]/np.linalg.norm(vn[i],axis=1,keepdims=True)
                dop=(np.sqrt(1-beta**2)/(1-beta*(tang*los).sum(1)))**2.4
                heat=np.clip((3.0/rr)**1.35,0,1)
                hot=np.array([1,.88,.66],F); mid=np.array([1,.46,.10],F); cool=np.array([.50,.10,.03],F)
                c=np.where((heat>.5)[:,None],mid+(hot-mid)*((heat-.5)*2)[:,None],cool+(mid-cool)*(heat*2)[:,None])
                em=c*(tex*edge*dop*(heat*2.2+.12))[:,None]
                op=np.clip(edge*(.25+.75*tex),0,.93)
                col[ids]+=em*trans[ids][:,None]; trans[ids]*=(1-op)
        p[alive]=pn; v[alive]=vn
        r=np.linalg.norm(pn,axis=1)
        fell=r<1.02; gone=(r>40)&((pn*vn).sum(1)>0)
        ids=alive[gone]; out[ids]=vn[gone]/np.linalg.norm(vn[gone],axis=1,keepdims=True); escaped[ids]=True
        alive=alive[~(fell|gone|(trans[alive]<.02))]
    if escaped.any():
        col[escaped]+=sky(out[escaped].astype(F))*trans[escaped][:,None]
    return col.reshape(y1-y0,W,3)
t=time.time()
img=np.concatenate([trace(y,min(y+100,H)) for y in range(0,H,100)])
def blur(a,r):
    small=Image.fromarray((np.clip(a,0,1)*255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r))
    return np.asarray(small,F)/255
b=np.maximum(img-.55,0)
img=img+blur(b,W/320)*.6+blur(b,W/70)*.7
img=1-np.exp(-img*1.45)          # filmic roll-off
img=np.clip(img,0,1)**(1/1.25)
img+= (np.random.default_rng(1).random(img.shape[:2])[...,None]-.5)/255
Image.fromarray((np.clip(img,0,1)*255).astype(np.uint8)).resize((OW,OH),Image.LANCZOS).save(sys.argv[3],quality=82,method=6)
print(time.time()-t)
