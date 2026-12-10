"""Conservative horizontal magnetometer calibration. No true-north inference."""
import math
from statistics import median

def fit(samples):
    if len(samples)<24:
        raise ValueError('有效样本不足')
    xs,ys,zs=zip(*samples)
    dx,dy=max(xs)-min(xs),max(ys)-min(ys)
    if min(dx,dy)<450 or max(dx,dy)>3.0*min(dx,dy):
        raise ValueError('旋转覆盖不足或附近磁干扰过大')
    if max(zs)-min(zs) > max(250,0.35*min(dx,dy)):
        raise ValueError('竖轴变化过大，保持水平并远离喇叭')
    c=((max(xs)+min(xs))/2,(max(ys)+min(ys))/2,dx/2,dy/2,median(zs))
    angles=sorted(heading(x,y,c) for x,y,_ in samples)
    if max(b-a for a,b in zip(angles,angles[1:]+[angles[0]+360]))>60:
        raise ValueError('还没有水平转完一整圈')
    radii=[math.hypot((x-c[0])/c[2],(y-c[1])/c[3]) for x,y,_ in samples]
    if sum(not .65<r<1.35 for r in radii)>len(radii)*.15:
        raise ValueError('磁场读数不稳定，请远离喇叭和铁磁物体')
    return c

def heading(x,y,c):
    return math.degrees(math.atan2((y-c[1])/c[3],(x-c[0])/c[2]))%360

def apply(raw,c):
    out=dict(raw)
    out['calibrated']=False
    if not c or raw.get('chip')!='QMC5883P':return out
    x,y,z=(raw.get(k) for k in ('x','y','z'))
    if None in (x,y,z):return out
    r=math.hypot((x-c[0])/c[2],(y-c[1])/c[3])
    if .65<r<1.35 and abs(z-c[4])<=max(250,.5*min(c[2],c[3])):
        out.update(calibrated=True,heading=round(heading(x,y,c),2),reference='magnetic')
    return out
