# -*- coding: utf-8 -*-
"""进刀候选活动的扩展压力特征。"""
import numpy as np
from .pressure_features import prev, rollmean

def add_features(p,pmin=0.0,pmax=85.0,fill=30.0):
    valid=np.isfinite(p)&(p>pmin)&(p<pmax)
    x=np.where(valid,p,np.nan).copy()
    for i in range(1,len(x)):
        miss=~np.isfinite(x[i]);x[i,miss]=x[i-1,miss]
    x=np.where(np.isfinite(x),x,fill)
    diff=x-prev(x,1);pair=valid&prev(valid,1)
    drop=np.where(pair,np.maximum(-diff-3,0),0)
    activity=(drop>3).astype(np.float32)
    F=[];names=[]
    def add(name,a):names.append(name);F.append(np.asarray(a,dtype=np.float32))
    add('quality_zero_ratio',(p==0).mean(axis=1));add('quality_bad_ratio',1-valid.mean(axis=1))
    add('quality_zero_adjacent',np.mean((~valid[:,1:])&(~valid[:,:-1]),axis=1))
    add('spatial_adjacent_drop',np.mean(activity[:,1:]*activity[:,:-1],axis=1))
    add('spatial_total_drop',drop.sum(axis=1)/p.shape[1]);add('spatial_activity_diff',np.mean(np.abs(np.diff(activity,axis=1)),axis=1))
    for w in [3,6,12,24,36]:
        add(f'drop_mean_{w}',rollmean(drop.mean(axis=1),w))
        add(f'active_frac_{w}',rollmean(activity.mean(axis=1),w))
        wd=rollmean(drop,w);ws=wd.sum(axis=1)
        c=np.divide((wd*np.arange(p.shape[1])).sum(axis=1),ws,out=np.zeros(len(p)),where=ws>0)
        add(f'centroid_{w}',c/p.shape[1]);add(f'centroid_travel_{w}',(c-prev(c,max(1,w//2)))/p.shape[1])
        add(f'drop_coverage_{w}',(wd>1.0).mean(axis=1));add(f'drop_peak_support_{w}',wd.max(axis=1))
    for q in range(8):
        seg=activity[:,q*p.shape[1]//8:(q+1)*p.shape[1]//8].mean(axis=1)
        for w in [3,12,24]:add(f'region_activity_{q}_{w}',rollmean(seg,w))
    return np.column_stack(F),names,valid

