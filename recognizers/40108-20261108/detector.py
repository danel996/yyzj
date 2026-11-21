# -*- coding: utf-8 -*-
"""40108 切刀识别器：压力特征 + 机器学习模型（ExtraTrees）判刀。

只负责“判刀”（`_decision`）与模型加载；刀号编号、锚点、state 等由平台层 CutTracker 提供。
"""
import numpy as np
import pandas as pd
from joblib import load
from scipy.stats import spearmanr

from yyzj.ingest.recognizer.registry import check_meta_owner
from yyzj.ingest.recognizer.tracker import CutTracker, nanarr

from .pressure_features import features
from .spatial_features import add_features
import json
import logging
from pathlib import Path

log = logging.getLogger("yyzj.recognizer.40108")


class PressureActivityService(CutTracker):
    uses_warmup = True

    def __init__(self, model_file, state_file, *, threshold=None, min_gap_bins=None,
                 valid_ratio_min=None, recognizer_id="40108-20261108", **kwargs):
        self.model = load(model_file)
        super().__init__(state_file, **kwargs)
        # 判定口径：配置留空时沿用模型文件内置值；覆盖时打印一行，便于现场核对
        for name, value in (('threshold', threshold), ('min_gap_bins', min_gap_bins),
                            ('valid_ratio_min', valid_ratio_min)):
            if value is not None and float(value) != float(self.model[name]):
                print(f'注意：{name} 使用配置值 {value}（模型内置 {self.model[name]}）')
        self.threshold = float(threshold if threshold is not None else self.model['threshold'])
        self.min_gap_bins = int(min_gap_bins if min_gap_bins is not None else self.model['min_gap_bins'])
        self.valid_ratio_min = float(valid_ratio_min if valid_ratio_min is not None
                                     else self.model['valid_ratio_min'])
        # 可选旁路契约：新模型包在 joblib 同目录放 <stem>.meta.json 或 meta.json；没有则跳过。
        self.model_contract = self._load_model_contract(Path(model_file))
        check_meta_owner(self.model_contract, recognizer_id)
        self._validate_model_contract()

    @staticmethod
    def _load_model_contract(model_file: Path) -> dict:
        """读取 joblib 同目录的可选 <stem>.meta.json；不存在时返回空字典。"""
        path = model_file.with_name("meta.json")
        if not path.is_file():
            path = model_file.with_name(model_file.stem + ".meta.json")
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _validate_model_contract(self):
        """模型训练时的判断周期/压力口径必须与当前配置一致。

        `decision_minutes`/压力范围/补齐值会改变特征分布，硬拒绝；
        `warmup_bins`/`bins_window` 只影响可用历史长度与起判时间，记录告警即可。
        """
        if not self.model_contract:
            return
        hard = {
            "decision_minutes": int(self.decision_minutes),
            "pressure_min": float(self.pressure_min),
            "pressure_max": float(self.pressure_max),
            "fill_value": float(self.fill_value),
        }
        for key, current in hard.items():
            if key not in self.model_contract:
                continue
            try:
                trained = int(self.model_contract[key]) if key == "decision_minutes" \
                    else float(self.model_contract[key])
            except (TypeError, ValueError):
                raise ValueError(f"切刀模型契约 {key} 非法：{self.model_contract[key]!r}")
            if abs(trained - current) > 1e-9:
                raise ValueError(
                    f"切刀模型按 {key}={trained} 训练，当前配置为 {current}；"
                    "这属于模型预处理口径，请换用匹配的模型或重新训练")
        soft = {
            "warmup_bins": int(self.warmup),
            "bins_window": int(self.bins_window),
        }
        for key, current in soft.items():
            if key not in self.model_contract:
                continue
            try:
                trained = int(self.model_contract[key])
            except (TypeError, ValueError):
                log.warning("切刀模型契约 %s 非法：%r，按当前配置 %s 继续",
                            key, self.model_contract[key], current)
                continue
            if trained != current:
                log.warning("切刀模型按 %s=%s 录制，当前配置为 %s；按当前配置继续",
                            key, trained, current)

    def _direction(self):
        m = self.st['minute_history']
        if len(m) < 12:
            return 0,0.0,0,0.0
        # 过去60分钟：22个连续空间分区，1分钟降压活动
        m = m[-61:]
        p = np.array([nanarr(x['l']) for x in m],dtype=float)
        if len(p)<12:
            return 0,0.0,0,0.0
        d = np.diff(p,axis=0)
        valid = np.isfinite(p[1:]) & np.isfinite(p[:-1])
        unload = valid & (d <= -2.5)
        Z=22
        marks=[]
        for z in range(Z):
            lo=z*self.n//Z;hi=(z+1)*self.n//Z
            den=valid[:,lo:hi].sum(axis=1)
            frac=unload[:,lo:hi].sum(axis=1)/np.maximum(den,1)
            frac=np.where(den>=max(3,(hi-lo)//2),frac,0)
            if frac.max()>=.15:
                marks.append((z,int(frac.argmax())))
        if len(marks)<7:
            return 0,0.0,len(marks),0.0
        x,y=np.asarray(marks).T
        if len(np.unique(y))<=1:
            return 0,0.0,len(marks),0.0
        rho=float(spearmanr(x,y).statistic)
        if not np.isfinite(rho):rho=0.
        span=float(np.percentile(y,85)-np.percentile(y,15))
        conf=abs(rho)*min(span/10.,1.)*min(len(marks)/12.,1.)
        return (1 if rho>0 else -1),round(conf,4),len(marks),round(rho,4)

    def _spatial_evidence(self, sign):
        """最近60分钟各区是否出现有效卸载；前70%按割煤方向排序。
        仅作为辅助审计，阈值未经1分钟现场数据标定，不用于强制证明整刀。
        """
        hist=self.st['minute_history'][-61:]
        if len(hist)<2:
            return 0.0,0.0
        p=np.array([nanarr(r['l']) for r in hist],dtype=float)
        valid=np.isfinite(p[1:])&np.isfinite(p[:-1])
        act=valid&(np.diff(p,axis=0)<=-2.5)
        Z=22
        hit=[]
        for z in range(Z):
            lo=z*self.n//Z;hi=(z+1)*self.n//Z
            den=valid[:,lo:hi].sum(axis=1)
            frac=act[:,lo:hi].sum(axis=1)/np.maximum(den,1)
            hit.append(bool(np.any((den>=max(3,(hi-lo)//2))&(frac>=.15))))
        arr=np.asarray(hit,dtype=float)
        if sign<0:
            arr=arr[::-1]
        front=int(round(Z*.70))
        return round(float(arr[:front].mean()),3),round(float(arr[front:].mean()),3)

    def _decision(self, rec):
        tm=pd.Timestamp(rec['t'])
        maintenance=self._in_maintenance(tm)
        bs=self.st['bins']
        # 预热只统计“有有效压力”的窗口：断采补出来的空 bin 不能冒充历史证据，
        # 否则断采后第一次判断就会用几乎全填充值的窗口打分（见设计定稿 Q6）。
        effective = sum(1 for b in bs if any(v is not None for v in (b.get('l') or [])))
        if effective < self.warmup:
            self.st['decisions'].append(dict(
                判断时间=rec['t'], 活动概率=None,
                状态=f'历史窗口预热中（有效 {effective}/{self.warmup}）',
                候选累计刀数=self.event_count()))
            return
        p=np.asarray([nanarr(x['l']) for x in bs],dtype=np.float32)
        x0,nm=features(p, self.pressure_min, self.pressure_max, self.fill_value)
        if len(nm)==len(self.model['feature_names']):
            X=x0;names=nm
        else:
            ext,n2,_=add_features(p, self.pressure_min, self.pressure_max, self.fill_value)
            X=np.column_stack([x0,ext]);names=nm+n2
        if names != self.model['feature_names']:
            raise ValueError('模型特征不一致，须使用同包的模型及特征代码')
        score=float(self.model['classifier'].predict_proba(X[-1:])[:,1][0])
        quality=float(np.mean(np.isfinite(p[-1]) & (p[-1]>self.pressure_min) & (p[-1]<self.pressure_max)))
        direction,confidence,zones,rho=self._direction()
        expected = -int(self.st['direction']) if self.st['direction'] else 0
        chosen = direction if confidence >= .5 else expected
        front_cov,rear_cov=self._spatial_evidence(chosen)
        thr=self.threshold
        if maintenance:
            # 保留进行中状态，检修期间禁止新增事件，也不根据静默清空活动
            self.st['paused_for_maintenance']=self.st['active']
            status='检修暂停' if self.st['active'] else '检修中'
        elif quality < self.valid_ratio_min:
            status='数据有效率不足，暂停计刀'
        else:
            self.st['paused_for_maintenance']=False
            if self.st['active']:
                if score < thr*.6:
                    self.st['quiet']+=1
                else:
                    self.st['quiet']=0
                self.st['active_peak']=max(self.st['active_peak'],score)
                # 至少连续两个5分钟静默才解除刀次锁
                if self.st['quiet']>=2:
                    self.st['active']=False
                    self.st['quiet']=0
                    status='活动结束，等待新活动'
                else:
                    status='同一候选刀活动中（不重复计刀）'
            else:
                gap=self.min_gap_bins*self.decision_minutes
                last=pd.Timestamp(self.st['last_event']) if self.st['last_event'] else None
                gap_ok=last is None or (tm-last).total_seconds()/60>=gap
                if score>=thr and gap_ok:
                    self.st['active']=True
                    self.st['active_peak']=score
                    self.st['quiet']=0
                    prevdir=int(self.st['direction'])
                    # W型方向约束仅用于辅助复核，不直接拒绝候选事件
                    note=''
                    if direction and confidence>=.50:
                        if prevdir and direction==prevdir: note='压力方向与W型预计方向冲突，需复核'
                        self.st['direction']=direction
                    elif prevdir:
                        note='方向证据不足，按W型规律预计下一刀反向，未经证实'
                        self.st['direction']=-prevdir
                    else:note='方向未知，需现场初始化'
                    if front_cov<.25:
                        note += ';前70%卸载覆盖较低，候选需重点复核'
                    seq=len(self.st['events'])+1
                    n=int(self.st.get('next_cut_no') or self.start_cut)
                    distance=round(float(self.st.get('next_distance_m')
                                         or (self.base_distance + self.advance)), 4)
                    ev=dict(相对刀数=n, 推进距离_m=distance,进刀时间=rec['t'],
                            压力采样时间=rec['t'],源时间=rec.get('source_time'),
                            活动评分=round(score,5),
                            传播方向=f'1#→{self.n}#' if self.st['direction']==1 else (f'{self.n}#→1#' if self.st['direction']==-1 else '不确定'),
                            方向置信度=confidence,有效响应分区数=zones,方向Spearman=rho,
                            前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,
                            复核说明=note,状态='算法候选，非现场确认完整刀',
                            left=rec['l'],right=rec['r'],
                            delivered=False)
                    self.st['events'].append(ev)
                    self.st['next_cut_no'] = n + 1
                    self.st['next_distance_m'] = round(distance + self.advance, 4)
                    self.st['last_event']=rec['t']
                    status='触发新候选刀次 +1'
                else:
                    status='未满足新的候选进刀触发条件'
        self.st['decisions'].append(dict(判断时间=rec['t'],活动概率=round(score,5),
                                        有效支架比例=round(quality,3),
                                        方向置信度=confidence,前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,状态=status,
                                        候选累计刀数=self.event_count()))
