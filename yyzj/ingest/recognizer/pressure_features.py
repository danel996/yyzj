# -*- coding: utf-8 -*-
"""同步立柱压力时空特征：只使用当前及历史采样。"""
import numpy as np
from scipy.ndimage import maximum_filter1d

def rollmean(a,w):
    a=np.asarray(a,dtype=float)
    s=np.cumsum(np.concatenate([np.zeros((1,)+a.shape[1:]),a],axis=0),axis=0)
    j=np.arange(len(a));left=np.maximum(0,j-w+1)
    return (s[j+1]-s[left])/(j-left+1).reshape((-1,)+(1,)*(a.ndim-1))
def prev(a,k):
    return np.concatenate([np.repeat(a[0:1],k,axis=0),a[:-k]],axis=0)
def features(p,pmin=0.0,pmax=85.0,fill=30.0):
    p=np.asarray(p,np.float32); T,N=p.shape
    good=np.isfinite(p)&(p>pmin)&(p<pmax)
    x=np.where(good,p,np.nan)
    # 0值排除; 仅用于计算的历史向前补齐，不制造压力跳变
    for i in range(1,T):
        bad=~np.isfinite(x[i]);x[i,bad]=x[i-1,bad]
    base=np.full(N,fill,dtype=np.float32)  # 固定初始化；禁止使用全月未来中位数
    x=np.where(np.isfinite(x),x,base)
    diff=x-prev(x,1)
    drop=np.where(good & prev(good,1),np.maximum(-diff,0),0)
    rebound=np.where(good & prev(good,1),np.maximum(diff,0),0)
    d8=(drop>=8).astype(float);d5=(drop>=5).astype(float);d12=(drop>=12).astype(float)
    F=[];names=[]
    def add(name,a):F.append(np.asarray(a,dtype=np.float32));names.append(name)
    for name,a in [('avg',np.mean(x,axis=1)),('std',np.std(x,axis=1)),('q10',np.quantile(x,.1,axis=1)),('q90',np.quantile(x,.9,axis=1)),('valid',good.mean(axis=1)),('mean_drop',drop.mean(axis=1)),('max_drop',np.max(drop,axis=1)),('rebound',rebound.mean(axis=1)),('drop5',d5.mean(axis=1)),('drop8',d8.mean(axis=1)),('drop12',d12.mean(axis=1)),('adj_gradient',np.mean(np.abs(np.diff(x,axis=1)),axis=1))]:add(name,a)
    for q in range(10):
        lo=q*N//10;hi=(q+1)*N//10
        add('area_d8_%02d'%q,d8[:,lo:hi].mean(axis=1));add('area_d5_%02d'%q,d5[:,lo:hi].mean(axis=1))
        add('area_drop_%02d'%q,drop[:,lo:hi].mean(axis=1))
    # 只利用当前和过去时刻，保证实际部署不会窥视未来
    for k in [1,2,3,6,12,18,24]:
        for nm,a in [('d5',d5.mean(axis=1)),('d8',d8.mean(axis=1)),('drop',drop.mean(axis=1)),('rebound',rebound.mean(axis=1))]:
            add(nm+'_lag_'+str(k),prev(a,k))
    for w in [3,6,12,18,24]:
        for nm,a in [('d5',d5.mean(axis=1)),('d8',d8.mean(axis=1)),('drop',drop.mean(axis=1)),('rebound',rebound.mean(axis=1))]:
            add(nm+'_mean_'+str(w),rollmean(a,w))
            add(nm+'_peak_'+str(w),maximum_filter1d(a,size=2*w-1,origin=w-1,mode='nearest'))
        # 最近一次降压活动在不同支架区段的时序差异
        b=rollmean(d8,w)
        for q in range(10):add('region_recent_'+str(w)+'_'+str(q),b[:,q*N//10:(q+1)*N//10].mean(axis=1))
    # 每时刻发生降压的平均支架位置，最近数次行进方向的弱信息
    weight=drop+1e-8;cent=(weight*np.arange(N)[None,:]).sum(axis=1)/weight.sum(axis=1)
    add('centroid',cent/N)
    for k in [3,6,12,18]:add('centroid_delta_'+str(k),(cent-prev(cent,k))/N)
    mat=np.column_stack(F)
    return np.nan_to_num(mat,nan=0,posinf=0,neginf=0),names

