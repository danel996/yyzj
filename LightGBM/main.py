"""
h=1 超前一步预测完整代码

设定：
  - 原始压力 <10 MPa 视为无效（设备故障/停工），置为 NaN
  - 目标：同一支架下一推进步的原始压力
  - 下一时刻原始压力 <10 MPa 的样本，标签不可信，剔除
  - 特征：50 维时序（含 lag_0）+ 11 维空间 = 61 维
  - 模型：LightGBM 点回归 + 分位数回归（τ=0.1/0.9）+ CQR 校准

输出：MAE、RMSE、RE<10/20/30、PICP、MPIW，以及分段诊断
"""

import numpy as np
import pandas as pd
import lightgbm as lgb
import os
import warnings
from pathlib import Path
warnings.filterwarnings("ignore")

# ==================== 参数 ====================
# 统一读取仓库 datas/ 下的 40109 长表（不复制到算法目录）
DATA_PATH = str(Path(__file__).resolve().parent.parent / "datas" / "40109总推进距离矿压数据集.xlsx")
DEFAULT_LAG_STEPS = 30
DEFAULT_ROLL_WINDOWS = [5, 10, 20, 50]
DEFAULT_VALID_MIN = 10.0
# 兼容独立脚本的旧名字；平台侧通过 adapter 传入按面配置
LAG_STEPS = DEFAULT_LAG_STEPS
ROLL_WINDOWS = DEFAULT_ROLL_WINDOWS
VALID_MIN = DEFAULT_VALID_MIN
SEED = 42
ALPHA = 0.2
Q_LOW, Q_HIGH = 0.1, 0.9


def _train_threads() -> int:
    """并行训练时由平台 runner 注入；独立脚本默认交给 LightGBM 自己决定。"""
    try:
        value = int(os.environ.get("YYZJ_TRAIN_THREADS", "0"))
    except ValueError:
        return -1
    return value if value > 0 else -1

COLUMN_MAP = {
    "工作面距离/m": "advance_distance",
    "工作面长度/m": "working_face_length",
    "顶板压力/Mpa": "pressure",
}


# ==================== 数据 ====================
def load_data(path):
    df = pd.read_excel(path, sheet_name=0)
    df.columns = [str(c).strip() for c in df.columns]
    df = df.rename(columns=COLUMN_MAP)

    for c in ["advance_distance", "working_face_length", "pressure"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    df = df.dropna(subset=["advance_distance", "working_face_length", "pressure"])
    df = df.sort_values(["working_face_length", "advance_distance"]).reset_index(drop=True)

    df["is_valid"] = (df["pressure"] >= VALID_MIN).astype(int)
    df["pressure_masked"] = df["pressure"].where(df["is_valid"] == 1, np.nan)
    return df


# ==================== 时序特征（h=1） ====================
def build_temporal_features(df, pressure_col, lag_steps=LAG_STEPS, roll_windows=ROLL_WINDOWS):
    """
    h=1：
      - 特征含 lag_0（当前压力 p_t），因为预测 p_{t+1} 时 p_t 已观测
      - 目标为下一行原始压力；下一行无效或不存在则 NaN
    """
    dfs = []

    for face_len, g in df.groupby("working_face_length"):
        g = g.sort_values("advance_distance").reset_index(drop=True)
        p = g[pressure_col].values.astype(float)
        raw = g["pressure"].values.astype(float)
        valid = g["is_valid"].values.astype(int)
        adv = g["advance_distance"].values.astype(float)
        n = len(g)

        feats, names = [], []

        # lag_0
        feats.append(p.copy()); names.append("lag_0")

        # 滞后
        for i in range(1, int(lag_steps) + 1):
            lag = np.full(n, np.nan); lag[i:] = p[:-i]
            feats.append(lag); names.append(f"lag_{i}")

        # 差分
        d1 = np.full(n, np.nan); d1[2:] = p[1:-1] - p[:-2]
        feats.append(d1); names.append("diff_1_lag")

        d2 = np.full(n, np.nan); d2[3:] = d1[2:-1] - d1[1:-2]
        feats.append(d2); names.append("diff_2_lag")

        # 滚动统计
        s = pd.Series(p).shift(1)
        for w in roll_windows:
            feats.extend([
                s.rolling(w, min_periods=1).mean().values,
                s.rolling(w, min_periods=1).std().values,
                s.rolling(w, min_periods=1).min().values,
                s.rolling(w, min_periods=1).max().values,
            ])
            names.extend([f"roll_mean_{w}", f"roll_std_{w}",
                          f"roll_min_{w}", f"roll_max_{w}"])

        # 推进速度
        ad = np.full(n, np.nan); ad[1:] = adv[1:] - adv[:-1]
        feats.append(ad); names.append("advance_diff")

        # h=1 目标
        next_raw = np.append(raw[1:], np.nan)
        next_valid = np.append(valid[1:], 0)
        target = np.where(next_valid == 1, next_raw, np.nan)

        fdf = pd.DataFrame(np.column_stack(feats), columns=names)
        fdf["__target__"] = target
        fdf["__advance__"] = adv
        fdf["__face__"] = float(face_len)
        dfs.append(fdf)

    return pd.concat(dfs, ignore_index=True)


# ==================== 空间特征 ====================
def build_spatial_features(df, pressure_col):
    """
    同断面邻居压力，无效邻居为 NaN。
    """
    work = df[["advance_distance", "working_face_length", pressure_col]].copy()
    work = work.rename(columns={pressure_col: "_p_"})

    pivot = work.pivot_table(
        index="advance_distance",
        columns="working_face_length",
        values="_p_",
        aggfunc="mean",
    ).sort_index()

    arr = pivot.values.astype(float)
    ids = pivot.columns.values

    def shift_col(a, k):
        out = np.full_like(a, np.nan)
        if k > 0:
            out[:, k:] = a[:, :-k]
        elif k < 0:
            out[:, :k] = a[:, -k:]
        return out

    l1, r1 = shift_col(arr, 1), shift_col(arr, -1)
    l2, r2 = shift_col(arr, 2), shift_col(arr, -2)
    l5, r5 = shift_col(arr, 5), shift_col(arr, -5)

    feats = {
        "sp_left1": l1, "sp_right1": r1,
        "sp_left2": l2, "sp_right2": r2,
        "sp_left5": l5, "sp_right5": r5,
        "sp_mean1": np.nanmean(np.stack([l1, r1]), axis=0),
        "sp_mean5": np.nanmean(np.stack([l5, r5]), axis=0),
        "sp_diff1": r1 - l1,
        "sp_diff2": r2 - l2,
        "sp_std5": np.nanstd(np.stack([l5, r5]), axis=0),
    }

    frames = []
    for name, mat in feats.items():
        tmp = pd.DataFrame(mat, index=pivot.index, columns=ids)
        tmp = tmp.reset_index().melt(
            id_vars="advance_distance",
            var_name="working_face_length",
            value_name=name,
        )
        frames.append(tmp)

    sp = frames[0]
    for f in frames[1:]:
        sp = sp.merge(f, on=["advance_distance", "working_face_length"], how="left")
    return sp


# ==================== 时间划分 ====================
def split_time(df, train_ratio=0.70, cal_ratio=0.15):
    t1 = np.quantile(df["__advance__"], train_ratio)
    t2 = np.quantile(df["__advance__"], train_ratio + cal_ratio)

    tr = df[df["__advance__"] <= t1].copy()
    ca = df[(df["__advance__"] > t1) & (df["__advance__"] <= t2)].copy()
    te = df[df["__advance__"] > t2].copy()
    return tr, ca, te


# ==================== 模型 ====================
def train_point(Xtr, ytr, Xca, yca):
    m = lgb.LGBMRegressor(
        objective="regression",
        learning_rate=0.05,
        num_leaves=31,
        max_depth=-1,
        min_child_samples=20,
        subsample=0.8,
        colsample_bytree=0.8,
        n_estimators=2000,
        random_state=SEED,
        verbosity=-1,
        n_jobs=_train_threads(),
    )
    m.fit(
        Xtr, ytr,
        eval_set=[(Xca, yca)],
        eval_metric="l2",
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )
    return m


def train_quantile(Xtr, ytr, Xca, yca, tau):
    m = lgb.LGBMRegressor(
        objective="quantile",
        alpha=tau,
        learning_rate=0.05,
        num_leaves=31,
        max_depth=-1,
        min_child_samples=20,
        subsample=0.8,
        colsample_bytree=0.8,
        n_estimators=2000,
        random_state=SEED,
        verbosity=-1,
        n_jobs=_train_threads(),
    )
    m.fit(
        Xtr, ytr,
        eval_set=[(Xca, yca)],
        eval_metric="quantile",
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )
    return m


def conformal_Q(m_low, m_high, Xca, yca, alpha=ALPHA):
    lo = m_low.predict(Xca)
    hi = m_high.predict(Xca)
    scores = np.maximum(lo - yca, yca - hi)
    n = len(scores)
    idx = int(np.ceil((1 - alpha) * (n + 1))) - 1
    idx = min(max(idx, 0), n - 1)
    return np.sort(scores)[idx]


# ==================== 评估 ====================
def evaluate(y_true, y_pred, lo, hi, tag=""):
    mae = np.mean(np.abs(y_true - y_pred))
    rmse = np.sqrt(np.mean((y_true - y_pred) ** 2))

    mask_re = y_true > 0
    re = np.abs(y_true[mask_re] - y_pred[mask_re]) / y_true[mask_re]
    r10 = np.mean(re < 0.10) * 100
    r20 = np.mean(re < 0.20) * 100
    r30 = np.mean(re < 0.30) * 100

    picp = np.mean((y_true >= lo) & (y_true <= hi)) * 100
    mpiw = np.mean(hi - lo)

    print(f"\n--- {tag} ---")
    print(f"  样本数 : {len(y_true)}")
    print(f"  MAE    : {mae:.4f} MPa")
    print(f"  RMSE   : {rmse:.4f} MPa")
    print(f"  RE<10% : {r10:.2f}%")
    print(f"  RE<20% : {r20:.2f}%")
    print(f"  RE<30% : {r30:.2f}%")
    print(f"  PICP   : {picp:.2f}%")
    print(f"  MPIW   : {mpiw:.3f} MPa")

    return {
        "tag": tag, "n": len(y_true), "MAE": mae, "RMSE": rmse,
        "RE10": r10, "RE20": r20, "RE30": r30,
        "PICP": picp, "MPIW": mpiw,
    }


def section_report(y_true, y_pred, tag):
    bins = [0, 25, 30, 35, 40, 45, 100]
    labels = ["<25", "25-30", "30-35", "35-40", "40-45", ">=45"]
    seg = pd.cut(y_true, bins=bins, labels=labels, right=False)

    print(f"\n--- {tag}：分段诊断 ---")
    rows = []
    for lab in labels:
        mask = seg == lab
        if mask.sum() == 0:
            continue
        yt, yp = y_true[mask], y_pred[mask]
        r = np.abs(yt - yp) / yt
        rows.append({
            "压力段": lab,
            "样本数": int(mask.sum()),
            "MAE": f"{np.mean(np.abs(yt - yp)):.3f}",
            "RE<10%": f"{np.mean(r < 0.10)*100:.1f}%",
            "RE<20%": f"{np.mean(r < 0.20)*100:.1f}%",
        })
    print(pd.DataFrame(rows).to_string(index=False))


# ==================== 主流程 ====================
def main():
    print("=" * 72)
    print("h=1 超前一步预测")
    print("=" * 72)

    # 1. 数据
    df = load_data(DATA_PATH)
    print(f"\n总样本: {len(df)}")
    print(f"有效样本（>=10 MPa）: {df['is_valid'].sum()}")
    print(f"无效样本（<10 MPa）: {(df['is_valid'] == 0).sum()}")

    # 2. 特征
    print("\n构建特征...")
    pcol = "pressure_masked"
    base = build_temporal_features(df, pcol)
    feat_cols = [c for c in base.columns if not c.startswith("__")]
    sp = build_spatial_features(df, pcol)
    sp_cols = [c for c in sp.columns if c.startswith("sp_")]

    data = base.merge(
        sp,
        left_on=["__advance__", "__face__"],
        right_on=["advance_distance", "working_face_length"],
        how="left",
    )
    print(f"时序特征: {len(feat_cols)}，空间特征: {len(sp_cols)}，"
          f"合计: {len(feat_cols) + len(sp_cols)}")

    # 3. 剔除目标无效
    n_before = len(data)
    data = data[data["__target__"].notna()].reset_index(drop=True)
    print(f"构建样本: {n_before}，剔除目标无效后: {len(data)}")

    # 4. 划分
    tr, ca, te = split_time(data)
    print(f"训练 {len(tr)} / 校准 {len(ca)} / 测试 {len(te)}")

    all_cols = feat_cols + sp_cols
    Xtr = tr[all_cols].astype(float); ytr = tr["__target__"].values
    Xca = ca[all_cols].astype(float); yca = ca["__target__"].values
    Xte = te[all_cols].astype(float); yte = te["__target__"].values

    # 5. 点模型
    print("\n训练点预测模型...")
    m_point = train_point(Xtr, ytr, Xca, yca)
    print(f"  点模型 best_iteration: {m_point.best_iteration_}")
    pred = m_point.predict(Xte)

    # 6. 分位数模型
    print("训练分位数模型...")
    m_low = train_quantile(Xtr, ytr, Xca, yca, Q_LOW)
    m_high = train_quantile(Xtr, ytr, Xca, yca, Q_HIGH)
    print(f"  下界 best_iteration: {m_low.best_iteration_}")
    print(f"  上界 best_iteration: {m_high.best_iteration_}")

    Q = conformal_Q(m_low, m_high, Xca, yca)
    print(f"  CQR 校准量 Q = {Q:.4f} MPa")

    lo = m_low.predict(Xte) - Q
    hi = m_high.predict(Xte) + Q

    # 7. 评估
    res = evaluate(yte, pred, lo, hi, tag="h=1 测试集")
    section_report(yte, pred, "h=1 测试集")

    # 8. 保存
    out = pd.DataFrame([res])
    out.to_csv("h1_final_results.csv", index=False, encoding="utf-8-sig")

    detail = te[["__advance__", "__face__", "__target__"]].copy()
    detail.columns = ["advance_distance", "working_face_length", "true_pressure"]
    detail["predicted_pressure"] = pred
    detail["lower"] = lo
    detail["upper"] = hi
    detail.to_csv("h1_test_predictions.csv", index=False, encoding="utf-8-sig")

    print("\n已保存：h1_final_results.csv / h1_test_predictions.csv")


if __name__ == "__main__":
    main()