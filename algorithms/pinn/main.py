"""
采动压力扩散方程约束模型
=================================================================

物理模型:
  dp/dt = D * d2p/dy2; D 为可学习扩散系数 (softplus > 0), 与网络参数联合反演
  波动场残差 (--fluct) 与 no-flux 边界项 (--bc) 作为消融选项, 默认关闭

数据口径:
  默认 target=raw, input=causal:
    - 标签为下一断面的原始实测压力
    - 输入只含目标断面之前的行, 且只做同断面空间滤波
  target=causal 为可选平滑趋势目标, 仅用于趋势分析; 不是 raw 单点预测

网络结构:
  Fourier 坐标编码 + Modified-MLP 门控残差
  区间由 conformal / ACI 校准

训练流程:
  1. Adam 阶段: warmup 后引入物理项, 高斯特征扰动, 余弦退火, 梯度裁剪, 早停
  2. gradient-norm 自适应加权或固定物理权重
  3. 因果训练: 沿推进方向分 bin 的因果权重
  4. RAR 自适应采样
  5. L-BFGS 二阶精修

运行: python main.py --mode predict|train|bench [--data <宽表或长表>]
"""
import os
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
import hashlib
import sys
import time
from pathlib import Path
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
import pandas as pd

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parents[1]
# 直接运行 `python algorithms/pinn/main.py` 时把仓库根加入 sys.path，供 yyzj.* 导入
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = PACKAGE_DIR / "outputs"
CACHE = PACKAGE_DIR / "artifacts" / "cache"
OUT.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

# 离线脚本默认读取工作区保留的宽表；--data 可指向宽表或长表
FILE_PATH = str(ROOT / "datas" / "40109总推进距离矿压数据.xlsx")
PRESSURE_COL, DISTANCE_COL, LENGTH_COL = "顶板压力/Mpa", "工作面距离/m", "工作面长度/m"
GRID_LENGTH, GRID_DISTANCE = 1.75, 0.865

import torch
import torch.nn as nn
import torch.optim as optim
from scipy.ndimage import median_filter
from sklearn.metrics import mean_squared_error

from yyzj.core.cancel import Cancelled
from yyzj.core.data import load_history_file

# ============================== 1. 数据清洗与预处理 ==============================
def load_and_clean(path=None, spacing=None, step=None):
    """读取宽表或长表, 展开为 (距离, 长度, 压力) 长表并剔除 p<=0。

    Parameters
    ----------
    path : str | Path | None
        宽表或长表路径；None 时用 FILE_PATH。
    spacing, step : float | None
        支架间距 / 每刀推进距离；None 时从长表推断，宽表回退 1.75 / 0.865。

    Returns
    -------
    data, n0, n1, grid_length, grid_distance
        grid_length 为支架间距, grid_distance 为每刀推进距离。
    """
    src = Path(path or FILE_PATH)
    if not src.exists():
        raise FileNotFoundError(
            f"找不到 PINN 数据文件：{src}\n"
            "请用 --data 指定宽表/长表（支持 40109总推进距离矿压数据.xlsx）")
    table, info = load_history_file(src, support_spacing_m=spacing)
    values = np.asarray(table.values, dtype=float)
    rows, cols = values.shape
    grid_length = float(spacing or info.support_spacing_m or GRID_LENGTH)
    grid_distance = float(step or info.step_m or GRID_DISTANCE)
    lengths = (np.arange(cols, dtype=float) + 1.0) * grid_length
    data = pd.DataFrame({
        PRESSURE_COL: values.reshape(-1),
        DISTANCE_COL: np.repeat(np.asarray(table.distance_m, dtype=float), cols),
        LENGTH_COL: np.tile(lengths, rows),
    })
    data = data.replace([np.inf, -np.inf], np.nan).dropna(
        subset=[PRESSURE_COL, DISTANCE_COL, LENGTH_COL]).copy()
    n0 = len(data)
    data = data[data[PRESSURE_COL] > 0]
    n1 = len(data)
    print(f"清洗: {n0} -> {n1} (剔除 {n0 - n1} 个 p<=0 无效值, 保留 {n1/n0*100:.1f}%)")
    return data, n0, n1, grid_length, grid_distance

def build_grid(data, grid_length=GRID_LENGTH, grid_distance=GRID_DISTANCE):
    data = data.copy()
    data["i_grid"] = (data[LENGTH_COL] / grid_length).round() * grid_length
    data["j_grid"] = (data[DISTANCE_COL] / grid_distance).round() * grid_distance
    grid = data.pivot_table(index="j_grid", columns="i_grid",
                            values=PRESSURE_COL, aggfunc="mean")
    grid = grid.sort_index().sort_index(axis=1)
    grid = grid.interpolate(axis=1, limit_direction="both")
    grid = grid.ffill(axis=0).T.fillna(grid.median(axis=1)).T.fillna(
        float(data[PRESSURE_COL].median()))
    return grid


def causal_smooth_target(raw, window=5, method="median", alpha=0.5):
    """Construct a causal smoothed target using only rows < r.

    y[r, c] is a function of raw[max(0, r-window):r, c] only.  Therefore the
    label for row r is available before the row-r measurement is observed.
    This is *not* the same prediction task as forecasting raw p(r, c); it is
    a smoothed pressure-level/trend target for supplementary warning analysis.
    """
    raw = np.asarray(raw, dtype=float)
    rows, cols = raw.shape
    out = np.empty_like(raw)
    if method == "ema":
        out[0] = raw[0]
        for r in range(1, rows):
            out[r] = alpha * out[r - 1] + (1.0 - alpha) * raw[r - 1]
        return out
    for r in range(rows):
        lo = max(0, r - window)
        if lo >= r:
            out[r] = raw[r]
        elif method == "mean":
            out[r] = raw[lo:r].mean(axis=0)
        elif method == "median":
            out[r] = np.median(raw[lo:r], axis=0)
        else:
            raise ValueError(f"unknown causal smoothing method: {method}")
    return out


PREPROC_CACHE_VERSION = 1


def _preproc_cache_file(path, target, input_mode, causal_window, causal_method,
                        causal_alpha, spacing, step):
    src = Path(path or FILE_PATH)
    stat = src.stat()
    raw = "|".join(str(x) for x in (
        PREPROC_CACHE_VERSION, src.resolve(), stat.st_size, stat.st_mtime_ns,
        target, input_mode, causal_window, causal_method, causal_alpha,
        spacing, step))
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return CACHE / f"preproc_{key}.npz"


def _load_preproc(cache_file, target, input_mode, causal_window, causal_method,
                  causal_alpha):
    z = np.load(cache_file, allow_pickle=False)
    grid_df = pd.DataFrame(z["grid"], index=z["index"], columns=z["columns"])
    inp, yfield, raw = z["inp"], z["yfield"], z["raw"]
    stats = {
        "raw": raw, "input": inp, "target": yfield, "clean": inp,
        "n_raw": int(z["n0"]), "n_clean": int(z["n1"]),
        "grid_length": float(z["grid_length"]),
        "grid_distance": float(z["grid_distance"]),
        "input_mode": input_mode, "target_mode": target,
        "causal_window": causal_window, "causal_method": causal_method,
        "causal_alpha": causal_alpha,
    }
    return grid_df, inp, yfield, stats


def preprocess(target="raw", input_mode="causal", causal_window=5,
               causal_method="median", causal_alpha=0.5, data=None,
               spacing=None, step=None, cache=True):
    """预处理管线, 默认采用无未来信息泄露的因果口径。

    Parameters
    ----------
    target : {"raw", "input", "causal"}
        - "raw": 目标是下一断面的原始实测压力 (默认)
        - "causal": 目标为只使用 r 之前测量的因果平滑压力 (趋势分析)
        - "input": 目标是因果输入滤波后的值 (平滑目标, 仍不含未来行)
    input_mode : {"causal", "none"}
        - "causal": 每个断面仅沿工作面长度方向做 3 点中值滤波, 不使用未来推进断面
        - "none": 直接使用原始网格
    data : str | Path | None
        宽表或长表路径；None 时用 FILE_PATH。
    spacing, step : float | None
        支架间距 / 每刀推进距离；宽表无法推断时需要显式给出。
    cache : bool
        命中 `artifacts/cache/preproc_*.npz` 时直接复用（键含文件 stat 与全部参数）。

    Returns
    -------
    grid_df, input_field, target_field, stats
    """
    if target not in ("raw", "input", "causal"):
        raise ValueError(f"unknown target mode: {target}")
    if input_mode not in ("causal", "none"):
        raise ValueError(f"unknown input mode: {input_mode}")

    cache_file = None
    if cache:
        try:
            cache_file = _preproc_cache_file(
                data, target, input_mode, causal_window, causal_method,
                causal_alpha, spacing, step)
            if cache_file.exists():
                return _load_preproc(cache_file, target, input_mode,
                                     causal_window, causal_method, causal_alpha)
        except (OSError, ValueError, KeyError):
            cache_file = None  # 损坏或读不到 stat 时重建

    data, n0, n1, grid_length, grid_distance = load_and_clean(
        data, spacing=spacing, step=step)
    grid_df = build_grid(data, grid_length, grid_distance)
    raw = grid_df.to_numpy(dtype=float)

    if input_mode == "causal":
        # 只沿工作面长度方向 (同一推进断面内) 做空间中值, 不跨推进断面,
        # 因此不会使用未来断面的测量值。
        inp = median_filter(raw, size=(1, 3), mode="nearest")
        inp = np.clip(inp, 1e-6, None)
    else:
        inp = np.clip(raw.copy(), 1e-6, None)

    if target == "raw":
        yfield = raw.copy()
    elif target == "causal":
        yfield = causal_smooth_target(raw, window=causal_window,
                                      method=causal_method,
                                      alpha=causal_alpha)
    else:
        yfield = inp.copy()

    stats = {
        "raw": raw, "input": inp, "target": yfield, "clean": inp,
        "n_raw": n0, "n_clean": n1,
        "grid_length": grid_length, "grid_distance": grid_distance,
        "input_mode": input_mode, "target_mode": target,
        "causal_window": causal_window, "causal_method": causal_method,
        "causal_alpha": causal_alpha,
    }
    if cache_file is not None:
        try:
            np.savez_compressed(
                cache_file, grid=raw, index=grid_df.index.to_numpy(),
                columns=grid_df.columns.to_numpy(),
                raw=raw, inp=inp, yfield=yfield, n0=n0, n1=n1,
                grid_length=grid_length, grid_distance=grid_distance)
        except OSError:
            pass
    return grid_df, inp, yfield, stats



# ============================== 2. 样本构建 ==============================
HISTORY, HALF_W = 8, 2

def _build_samples_loop(input_field, target_field=None, history=HISTORY, half_w=HALF_W):
    """旧的双层循环实现，保留作向量化等价性测试的参照。"""
    if target_field is None:
        target_field = input_field
    if input_field.shape != target_field.shape:
        raise ValueError("input_field and target_field must have the same shape")
    rows, cols = input_field.shape
    history, half_w = int(history), int(half_w)
    X, y, rids, cids = [], [], [], []
    for r in range(history, rows):
        for c in range(half_w, cols - half_w):
            block = input_field[r - history:r, c - half_w:c + half_w + 1][::-1]
            recent = block[:, half_w]
            spatial = block[0]
            diffs = recent[:-1] - recent[1:]
            eng = np.array([
                recent[0] - recent[1],            # 时间一阶差分
                recent[0] - 2 * recent[1] + recent[2],  # 时间二阶差分(曲率)
                recent.mean(), recent.std(), recent.max(),
                spatial.mean(), spatial.std(),
                c / (cols - 1),                    # 归一化位置
                diffs.max(),                       # 最大压力突变(新增)
            ])
            X.append(np.r_[block.ravel(), eng])
            y.append(target_field[r, c])
            rids.append(r); cids.append(c)
    return (np.asarray(X, dtype=np.float32), np.asarray(y, dtype=np.float32),
            np.asarray(rids), np.asarray(cids))


def build_samples(input_field, target_field=None, history=HISTORY, half_w=HALF_W):
    """h×w 历史时空窗口 + 9 工程特征, 预测下一断面压力。

    input_field 只提供 r-history..r-1 行 (严格过去), target_field[r,c] 为标签。
    默认 target_field=input_field; 如需严格无泄露的原始测量目标, 传入原始网格。
    使用 `sliding_window_view` 向量化，行主序与旧双层循环逐元素一致。
    """
    if target_field is None:
        target_field = input_field
    if input_field.shape != target_field.shape:
        raise ValueError("input_field and target_field must have the same shape")
    rows, cols = input_field.shape
    history, half_w = int(history), int(half_w)
    n_rows = rows - history
    n_cols = cols - 2 * half_w
    feat_dim = history * (2 * half_w + 1) + 9
    if n_rows <= 0 or n_cols <= 0:
        return (np.empty((0, feat_dim), dtype=np.float32),
                np.empty(0, dtype=np.float32),
                np.empty(0, dtype=int), np.empty(0, dtype=int))

    windows = sliding_window_view(input_field, (history, 2 * half_w + 1))
    # windows[r, c] 覆盖过去 history 行；翻转时间轴后与循环内 block 一致
    blocks = windows[:n_rows, :, ::-1, :]
    flat = blocks.reshape(n_rows * n_cols, -1)
    recent = blocks[..., half_w]        # (n_rows, n_cols, history)
    spatial = blocks[..., 0, :]         # (n_rows, n_cols, 2*half_w+1)
    diffs = recent[..., :-1] - recent[..., 1:]
    pos = np.arange(half_w, cols - half_w, dtype=float) / (cols - 1)
    eng = np.stack([
        recent[..., 0] - recent[..., 1],
        recent[..., 0] - 2 * recent[..., 1] + recent[..., 2],
        recent.mean(axis=-1), recent.std(axis=-1), recent.max(axis=-1),
        spatial.mean(axis=-1), spatial.std(axis=-1),
        np.broadcast_to(pos, (n_rows, n_cols)),
        diffs.max(axis=-1),
    ], axis=-1).reshape(n_rows * n_cols, -1)
    X = np.concatenate([flat, eng], axis=1).astype(np.float32)
    y = target_field[history:, half_w:cols - half_w].reshape(-1).astype(np.float32)
    rids = np.repeat(np.arange(history, rows), n_cols)
    cids = np.tile(np.arange(half_w, cols - half_w), n_rows)
    return X, y, rids, cids


def audit_no_leakage(input_field, target_field, X, y, rids, cids,
                     train, valid, cal, test, history=HISTORY, half_w=HALF_W):
    """检查样本构造与切分的硬性约束, 返回可打印的审计字典。"""
    rids = np.asarray(rids); cids = np.asarray(cids)
    history, half_w = int(history), int(half_w)
    checks = {}
    checks["target_matches_field"] = bool(np.allclose(
        y, target_field[rids, cids], rtol=1e-5, atol=1e-4))
    # 逐样本检查: 输入行必须全部 < 目标行, 且与 build_samples 的窗口一致
    ok_rows = True
    ok_block = True
    H, W = history, 2 * half_w + 1
    for i in range(len(rids)):
        r, c = int(rids[i]), int(cids[i])
        if not (r - history >= 0 and r - 1 < r):
            ok_rows = False; break
        block = input_field[r - history:r, c - half_w:c + half_w + 1][::-1]
        if not np.allclose(X[i, :H * W], block.ravel(), rtol=1e-5, atol=1e-4):
            ok_block = False; break
    checks["input_rows_strictly_before_target"] = bool(ok_rows)
    checks["input_window_matches_past"] = bool(ok_block)
    checks["train_test_rows_disjoint"] = bool(
        np.intersect1d(rids[train], rids[test]).size == 0)
    checks["split_order"] = bool(
        rids[train].max() < rids[valid].min() <= rids[valid].max()
        < rids[cal].min() <= rids[cal].max() < rids[test].min())
    checks["n_train/valid/cal/test"] = (
        int(train.sum()), int(valid.sum()), int(cal.sum()), int(test.sum()))
    return checks


def coords(rids, cids, n_adv, n_len):
    t = np.asarray(rids, dtype=np.float32) / n_adv
    yy = np.asarray(cids, dtype=np.float32) / n_len
    return np.stack([t, yy], axis=1)

def four_way_split(rids, n_rows, history=HISTORY):
    t_end = max(int(history) + 1, int(n_rows * 0.60))
    v_end = max(t_end + 1, int(n_rows * 0.70))
    c_end = max(v_end + 1, int(n_rows * 0.80))
    return (rids < t_end,
            (rids >= t_end) & (rids < v_end),
            (rids >= v_end) & (rids < c_end),
            rids >= c_end)

# ============================== 3. 网络架构 (Modified-MLP) ==============================
class ModifiedMLP(nn.Module):
    """Wang et al. 2021: Fourier 坐标编码 + 门控残差 Modified-MLP + 概率双头"""
    def __init__(self, feat_dim, hidden=128, depth=4, ff_dim=32, ff_scale=2.0,
                 skip_recent=False, half_w=HALF_W):
        super().__init__()
        self.skip_recent = skip_recent
        self.half_w = int(half_w)
        self.register_buffer("B", torch.randn(2, ff_dim) * ff_scale)
        self.w1 = nn.Linear(feat_dim + ff_dim * 2, hidden)      # U = tanh(W1 x)
        layers = []
        for _ in range(depth - 2):
            layers += [nn.Linear(hidden, hidden), nn.Tanh()]
        self.stack = nn.Sequential(*layers)                     # V = stack(U)
        self.wz = nn.Linear(hidden, hidden)                     # 门控 z
        self.head_mu = nn.Linear(hidden, 1)
        self.head_lns = nn.Linear(hidden, 1)
        for m in self.modules():
            if isinstance(m, nn.Linear):
                nn.init.xavier_uniform_(m.weight)
                nn.init.zeros_(m.bias)

    def forward(self, feats, xy):
        enc = torch.cat([torch.sin(xy @ self.B), torch.cos(xy @ self.B)], dim=-1)
        x = torch.cat([feats, enc], dim=-1)
        U = torch.tanh(self.w1(x))
        V = self.stack(U)
        z = torch.sigmoid(self.wz(U))
        h = z * V + (1 - z) * U
        mu = self.head_mu(h)
        if self.skip_recent:
            mu = mu + feats[:, self.half_w:self.half_w + 1]
        lns = self.head_lns(h)
        sg = torch.clamp(torch.nn.functional.softplus(lns), min=0.05, max=5.0)
        return mu, sg

def nll_loss(mu, sg, y):
    return torch.mean(0.5 * torch.log(sg ** 2) + (y - mu) ** 2 / (2 * sg ** 2))


def nll_mse_loss(mu, sg, y):
    """MSE 主导 + 轻量 NLL 校准 sigma: 兼顾点精度与不确定性"""
    mse = torch.mean((y - mu) ** 2)
    nll = torch.mean(0.5 * torch.log(sg ** 2) + (y - mu) ** 2 / (2 * sg ** 2))
    return mse + 0.1 * nll

# ============================== 4. 物理: 扩散方程 ==============================
def pde_residual(model, feats, xy, D, dmt=None, ridx=None):
    """波动场扩散残差: r = (pt - F_t) - D*pyy
    F_t = dp_bar/dt (断面均值随推进的变化率, detached 数值差分)
    dmt: [n_adv] 行均值时间导数张量; ridx: 配点对应断面索引 (long)"""
    xy = xy.clone().requires_grad_(True)
    p, _ = model(feats.detach(), xy)
    g = torch.autograd.grad(p, xy, grad_outputs=torch.ones_like(p),
                            create_graph=True)[0]
    pt, py = g[:, 0], g[:, 1]
    pyy = torch.autograd.grad(py, xy, grad_outputs=torch.ones_like(py),
                              create_graph=True)[0][:, 1]
    r = pt - D * pyy
    if dmt is not None and ridx is not None:
        r = r - dmt[ridx]
    return r


def boundary_grad_y(model, feats, xy):
    """边界点 dp/dy (d(dp)/dy = dp/dy, 均值项与 y 无关, 无需修正)"""
    xy = xy.clone().requires_grad_(True)
    p, _ = model(feats.detach(), xy)
    g = torch.autograd.grad(p, xy, grad_outputs=torch.ones_like(p),
                            create_graph=True)[0]
    return g[:, 1]

def phys_units(D_eff, n_adv, n_len, grid_distance=GRID_DISTANCE, grid_length=GRID_LENGTH):
    """归一化系数 -> 物理单位（推进步长/支架间距由工作面几何提供）"""
    A = n_adv * grid_distance          # 总推进长度 m
    B = n_len * grid_length            # 工作面总长 m
    return D_eff * B ** 2 / A


def model_device(model):
    return next(model.parameters()).device


def make_row_slices(rids):
    """样本按断面分组: {row: (start, end)} (build_samples 按行主序生成)"""
    rs = np.asarray(rids)
    uniq, idx = np.unique(rs, return_index=True)
    order = np.argsort(idx)
    uniq, idx = uniq[order], idx[order]
    out = {}
    for i, r in enumerate(uniq):
        s0 = int(idx[i])
        s1 = int(idx[i + 1]) if i + 1 < len(uniq) else len(rs)
        out[int(r)] = (s0, s1)
    return out


def compute_dmt_profile(model, Xs, xys, row_slices, n_adv):
    """截面均值剖面 F(r)=mean_c p_hat(r,c) 及 dmt = n_adv * dF/dr (中心差分, detached)"""
    dev = model_device(model)
    Xs, xys = Xs.to(dev), xys.to(dev)
    model.eval()
    with torch.no_grad():
        F = torch.zeros(n_adv, device=dev)
        first_r = None
        for r, (s0, s1) in row_slices.items():
            if s1 <= s0:
                continue
            mu, _ = model(Xs[s0:s1], xys[s0:s1])
            F[r] = mu.mean()
            if first_r is None:
                first_r = r
        if first_r is None:
            return torch.zeros(n_adv, device=dev)
        for r in range(first_r):
            F[r] = F[first_r]
    dF = torch.zeros_like(F)
    dF[1:-1] = (F[2:] - F[:-2]) * 0.5
    dF[0] = F[1] - F[0]
    dF[-1] = F[-1] - F[-2]
    return (dF * float(n_adv)).detach().to(dev)

# ============================== 5. 训练  ==============================
def grad_norm(params):
    g = torch.cat([p.grad.reshape(-1) for p in params if p.grad is not None])
    return g.norm().item()

class Trainer:
    def __init__(self, args, X, y, xy, train, valid, sx, sy, n_adv, n_len,
                 rids=None, clean=None):
        self.args = args
        _d = getattr(args, "device", "auto")
        # 不使用 CPU autocast：bf16 在 CPU 上实测比 fp32 慢约 20 倍
        if _d == "cpu":
            dev = "cpu"
        elif _d == "cuda":
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        self.xt = torch.tensor(sx.transform(X[train]), dtype=torch.float32)
        self.yt = torch.tensor(sy.transform(y[train].reshape(-1, 1)).flatten(),
                               dtype=torch.float32).unsqueeze(1)
        self.xyt = torch.tensor(xy[train], dtype=torch.float32)
        self.xv = torch.tensor(sx.transform(X[valid]), dtype=torch.float32)
        self.yv = torch.tensor(sy.transform(y[valid].reshape(-1, 1)).flatten(),
                               dtype=torch.float32).unsqueeze(1)
        self.xyv = torch.tensor(xy[valid], dtype=torch.float32)
        self.dev = dev
        self.n_adv, self.n_len = n_adv, n_len
        self.history = int(getattr(args, "history", HISTORY))
        self.half_w = int(getattr(args, "half_w", HALF_W))
        torch.manual_seed(args.seed); np.random.seed(args.seed)
        self.model = ModifiedMLP(X.shape[1], hidden=args.hidden, depth=args.depth,
                                 ff_dim=args.ff_dim, ff_scale=args.ff_scale,
                                 skip_recent=args.skip_recent, half_w=self.half_w)
        self.D = nn.Parameter(torch.tensor(args.D_init))
        self.sx, self.sy = sx, sy
        if args.loss == "nll":
            self.loss_fn = nll_loss
        elif args.loss == "pure_mse":
            self.loss_fn = lambda mu, sg, y: torch.mean((y - mu) ** 2)
        elif args.loss == "huber":
            delta = float(getattr(args, "huber_delta", 1.0))
            self.loss_fn = lambda mu, sg, y: torch.nn.functional.huber_loss(
                mu, y, delta=delta)
        else:
            self.loss_fn = nll_mse_loss
        self.hist = {"epoch": [], "train": [], "val": [], "lam": [],
                     "D": [], "eps": [], "pde_rms": [], "lam_bc": []}
        # ---- 波动场引导 + 边界残差配点 ----
        self.rids_all = None if rids is None else np.asarray(rids)
        if self.rids_all is not None:
            self.rids_train = self.rids_all[train]
            self.row_slices = make_row_slices(self.rids_all)
        else:
            self.rids_train, self.row_slices = None, None
        self.Xs_all = torch.tensor(sx.transform(X), dtype=torch.float32)
        self.xys_all = torch.tensor(xy, dtype=torch.float32)
        self.dmt = None
        self.coll_rows = None
        if clean is not None and not getattr(args, "no_bc", False):
            self.xt_bc, self.xyt_bc = self._build_boundary(clean, sx, n_adv, n_len)
        else:
            self.xt_bc, self.xyt_bc = None, None
        # 设备迁移
        self.model.to(self.dev)
        self.D = nn.Parameter(self.D.detach().to(self.dev))
        self.xt, self.yt, self.xyt = (self.xt.to(self.dev), self.yt.to(self.dev),
                                      self.xyt.to(self.dev))
        self.xv, self.yv, self.xyv = (self.xv.to(self.dev), self.yv.to(self.dev),
                                      self.xyv.to(self.dev))
        if self.xt_bc is not None:
            self.xt_bc = self.xt_bc.to(self.dev)
            self.xyt_bc = self.xyt_bc.to(self.dev)

    def _build_boundary(self, clean, sx, n_adv, n_len, n_rows=16):
        """两端边界配点 (c=0 与 c=n_len-1), 窗口用边缘复制填充"""
        history, half_w = self.history, self.half_w
        pad = np.pad(clean, ((0, 0), (half_w, half_w)), mode="edge")
        r_hi = max(history + 2, int(n_adv * getattr(self.args, "train_frac", 0.60)) - 3)
        rows = np.unique(np.linspace(history + 1, r_hi, n_rows).round().astype(int))
        feats, xys = [], []
        for r in rows:
            for c, cp in ((0, half_w), (n_len - 1, n_len - 1 + half_w)):
                block = pad[r - history:r, cp - half_w:cp + half_w + 1][::-1]
                recent = block[:, half_w]
                spatial = block[0]
                diffs = recent[:-1] - recent[1:]
                eng = np.array([recent[0] - recent[1],
                                recent[0] - 2 * recent[1] + recent[2],
                                recent.mean(), recent.std(), recent.max(),
                                spatial.mean(), spatial.std(),
                                c / (n_len - 1), diffs.max()])
                feats.append(np.r_[block.ravel(), eng])
                xys.append([r / n_adv, c / (n_len - 1)])
        fb = sx.transform(np.asarray(feats, dtype=np.float32))
        return (torch.tensor(fb, dtype=torch.float32),
                torch.tensor(np.asarray(xys, dtype=np.float32), dtype=torch.float32))

    def D_eff(self):
        """扩散系数强制为正 (softplus 约束)"""
        return torch.nn.functional.softplus(self.D)

    # ---- 配点池与 RAR ----
    def init_pde_pool(self):
        n = self.args.n_pde
        idx = torch.randperm(len(self.xt))[:n * 4]
        self.pool = idx
        self.resample_rar()   # 初始直接用池前 n 个

    def resample_rar(self):
        """RAR: 在候选池中按波动场残差大小选 top-n 作为配点"""
        n = self.args.n_pde
        if len(self.pool) <= n:
            self.coll = self.pool
            self._sync_coll_rows()
            return
        cand = self.pool[:n * 4]
        ridx = (torch.tensor(self.rids_train[cand], dtype=torch.long,
                             device=self.dev)
                if self.rids_train is not None else None)
        with torch.enable_grad():
            r = pde_residual(self.model, self.xt[cand], self.xyt[cand],
                             self.D_eff(), dmt=self.dmt, ridx=ridx)
        idx = torch.argsort(r.detach() ** 2, descending=True)[:n].cpu()
        self.coll = cand[idx]
        self._sync_coll_rows()

    def _sync_coll_rows(self):
        if self.rids_train is not None:
            coll_np = (self.coll.numpy() if torch.is_tensor(self.coll)
                       else np.asarray(self.coll))
            self.coll_rows = torch.tensor(self.rids_train[coll_np],
                                          dtype=torch.long, device=self.dev)

    # ---- gradient-norm 自适应加权 ----
    def gradnorm_lambda(self, n=128):
        """gradient-norm 自适应权重: 返回 (lam_r, lam_bc)"""
        sub = self.coll[:n]
        ridx = self.coll_rows[:n] if self.coll_rows is not None else None
        self.model.zero_grad(set_to_none=True)
        mu, sg = self.model(self.xt[sub], self.xyt[sub])
        ld = self.loss_fn(mu, sg, self.yt[sub])
        ld.backward(retain_graph=True)
        gd = grad_norm(self.model.parameters())
        self.model.zero_grad(set_to_none=True)
        r = pde_residual(self.model, self.xt[sub], self.xyt[sub], self.D_eff(),
                         dmt=self.dmt, ridx=ridx)
        lp = torch.mean(r ** 2)
        lp.backward()
        gp = grad_norm(self.model.parameters())
        self.model.zero_grad(set_to_none=True)
        gbc = None
        if self.xt_bc is not None:
            py_bc = boundary_grad_y(self.model, self.xt_bc, self.xyt_bc)
            lbc = torch.mean(py_bc ** 2)
            lbc.backward()
            gbc = grad_norm(self.model.parameters())
            self.model.zero_grad(set_to_none=True)
        return gp / (gd + 1e-10), (gbc / (gd + 1e-10) if gbc is not None else None)

    # ---- 因果权重 ----
    def causal_weight(self, t, bins, cum_prev, eps):
        b = (t * bins).long().clamp(0, bins - 1)
        return torch.exp(-eps * cum_prev[b])

    def update_causal_stats(self, r, t, bins, ema):
        b = (t * bins).long().clamp(0, bins - 1)
        s2 = torch.zeros(bins, device=r.device)
        cnt = torch.zeros(bins, device=r.device)
        s2.scatter_add_(0, b, r.detach() ** 2)
        cnt.scatter_add_(0, b, torch.ones_like(b, dtype=torch.float32))
        cur = s2 / cnt.clamp(min=1)
        ema = ema.to(r.device)
        return 0.9 * ema + 0.1 * cur, cur

    # ---- Adam 阶段 ----
    def train_adam(self, progress=None, cancel=None):
        a = self.args
        if cancel is not None and cancel():
            raise Cancelled("PINN 训练已取消")
        opt = optim.AdamW(list(self.model.parameters()) + [self.D],
                          lr=a.lr, weight_decay=1e-4)
        sched = optim.lr_scheduler.CosineAnnealingLR(opt, T_max=a.epochs, eta_min=1e-6)
        if (not a.no_fluct) and self.rids_all is not None:
            self.dmt = compute_dmt_profile(self.model, self.Xs_all, self.xys_all,
                                           self.row_slices, self.n_adv)
        self.init_pde_pool()
        lam_ema = 1.0
        lam_bc = 1.0
        eps = a.eps0
        bin_ema = torch.zeros(a.bins, device=self.dev)
        best = {"loss": float("inf"), "sd": None, "D": a.D_init}
        best_epoch = None
        pat = 0
        vl = float("inf")
        t0 = time.time()
        for ep in range(a.epochs):
            if cancel is not None and cancel():
                raise Cancelled("PINN 训练已取消")
            if ((not a.no_fluct) and self.rids_all is not None
                    and ep % max(1, a.dmt_refresh) == 0):
                self.dmt = compute_dmt_profile(self.model, self.Xs_all,
                                               self.xys_all, self.row_slices,
                                               self.n_adv)
            self.model.train()
            eps = a.eps0 * (a.eps_max / a.eps0) ** (ep / max(1, a.epochs))
            idx = torch.randperm(len(self.xt))
            nb = max(1, len(self.xt) // a.batch)
            pde_every = max(1, int(getattr(a, "pde_every", 1)))
            for i in range(nb):
                b = idx[i * a.batch:(i + 1) * a.batch]
                xb = self.xt[b]
                if a.jitter > 0:
                    xb = xb + a.jitter * torch.randn_like(xb)
                opt.zero_grad()
                mu, sg = self.model(xb, self.xyt[b])
                loss = self.loss_fn(mu, sg, self.yt[b])
                if ep >= a.warmup and i % pde_every == 0:
                    r = pde_residual(self.model, self.xt[self.coll], self.xyt[self.coll],
                                     self.D_eff(), dmt=self.dmt,
                                     ridx=self.coll_rows)
                    if a.no_causal:
                        w = torch.ones_like(r)
                    else:
                        w = self.causal_weight(self.xyt[self.coll][:, 0], a.bins,
                                               bin_ema, eps)
                    # 隔步时默认按 pde_every 放大，保持 PDE 项的平均权重；
                    # pde_rescale=False 时改为只降低 PDE 更新频率（Adam 下更稳）
                    pde_scale = pde_every if getattr(a, "pde_rescale", True) else 1
                    loss = loss + pde_scale * lam_ema * torch.mean(w * r ** 2)
                    if self.xt_bc is not None and not a.no_bc:
                        py_bc = boundary_grad_y(self.model, self.xt_bc, self.xyt_bc)
                        loss = loss + pde_scale * lam_bc * torch.mean(py_bc ** 2)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                opt.step()
            sched.step()
            # 因果统计更新
            with torch.enable_grad():
                r = pde_residual(self.model, self.xt[self.coll], self.xyt[self.coll],
                                 self.D_eff(), dmt=self.dmt,
                                 ridx=self.coll_rows)
                bin_ema, _ = self.update_causal_stats(
                    r, self.xyt[self.coll][:, 0], a.bins, bin_ema)
            # gradient-norm 自适应权重
            if getattr(a, "lam_fixed", None) is not None:
                lam_ema = float(a.lam_fixed)
            elif ep >= a.warmup and not a.no_gradnorm:
                lam_new, lbc_new = self.gradnorm_lambda()
                if np.isfinite(lam_new):
                    lam_ema = 0.9 * lam_ema + 0.1 * lam_new
                    lam_ema = min(max(lam_ema, 1e-3), a.lam_cap)
                if lbc_new is not None and np.isfinite(lbc_new):
                    lam_bc = 0.9 * lam_bc + 0.1 * lbc_new
                    lam_bc = min(max(lam_bc, 1e-3), a.lam_cap)
            elif not a.no_gradnorm:
                lam_ema = min(max(lam_ema, 1e-3), a.lam_cap)
            # RAR
            if (not a.no_rar) and ep > 0 and ep % a.rar_interval == 0:
                self.resample_rar()
            # 验证
            self.model.eval()
            with torch.no_grad():
                vmu, vsg = self.model(self.xv, self.xyv)
                vl = self.loss_fn(vmu, vsg, self.yv).item()
            pde_rms = float(torch.sqrt(torch.mean(r.detach() ** 2)))
            self.hist["epoch"].append(ep + 1)
            self.hist["train"].append(loss.item())
            self.hist["val"].append(vl)
            self.hist["lam"].append(lam_ema)
            self.hist["D"].append(self.D_eff().item())
            self.hist["eps"].append(eps)
            self.hist["pde_rms"].append(pde_rms)
            self.hist["lam_bc"].append(lam_bc)
            if progress is not None and ((ep + 1) % 10 == 0 or ep == 0):
                progress(ep + 1, a.epochs, float(vl))
            physics_active = ep >= a.warmup
            if physics_active:
                if vl < best["loss"]:
                    best = {"loss": vl,
                            "sd": {k: v.clone() for k, v in self.model.state_dict().items()},
                            "D": self.D_eff().item()}
                    best_epoch = ep + 1
                    pat = 0
                else:
                    pat += 1
            else:
                # 物理 warmup 阶段不参与最佳 checkpoint 选择
                pat = 0
            if (ep + 1) % 50 == 0:
                print(f"[{ep+1:04d}] train={loss.item():.4f} val={vl:.4f} "
                      f"lam={lam_ema:.3f} D={self.D_eff().item():.4f} "
                      f"eps={eps:.3f} pde={pde_rms:.5f} lbc={lam_bc:.2f} "
                      f"({time.time()-t0:.0f}s)")
            if physics_active and pat >= a.patience:
                print(f"Adam 早停于 {ep + 1} (best epoch={best_epoch})")
                break
        if best["sd"] is None:
            print("[警告] 物理阶段未产生有效 checkpoint, 回退到当前模型")
            best = {"loss": vl,
                    "sd": {k: v.clone() for k, v in self.model.state_dict().items()},
                    "D": self.D_eff().item()}
            best_epoch = ep + 1
        self.model.load_state_dict(best["sd"])
        self.best_D = best["D"]
        self.best_epoch = best_epoch
        self.best_val = best["loss"]
        self.best_ep = best_epoch
        print(f"Adam 完成: D={self.best_D:.4f} best_epoch={self.best_epoch} "
              f"best_val={self.best_val:.5f}")

    # ---- L-BFGS 精修 ----
    def train_lbfgs(self, sub=4096, cancel=None):
        if cancel is not None and cancel():
            raise Cancelled("PINN 训练已取消")
        a = self.args
        outer = max(1, int(getattr(a, "lbfgs_outer", 5)))
        n_pde = max(1, min(int(getattr(a, "n_pde", 256)), len(self.xt)))
        idx = torch.randperm(len(self.xt))[:sub]
        xb, yb, xyb = self.xt[idx], self.yt[idx], self.xyt[idx]
        # PDE 项只用 n_pde 个配点，与 Adam 阶段口径一致
        pidx = idx[:n_pde]
        xp, xyp = self.xt[pidx], self.xyt[pidx]
        if (not a.no_fluct) and self.rids_all is not None:
            self.dmt = compute_dmt_profile(self.model, self.Xs_all, self.xys_all,
                                           self.row_slices, self.n_adv)
        ridx = (torch.tensor(self.rids_train[pidx], dtype=torch.long,
                             device=self.dev)
                if self.rids_train is not None else None)
        D = nn.Parameter(torch.log(torch.tensor(self.best_D, device=self.dev)
                                   + 1e-6))
        params = list(self.model.parameters()) + [D]
        opt = optim.LBFGS(params, lr=1.0, max_iter=10, history_size=20,
                          tolerance_grad=1e-8, tolerance_change=1e-9)
        prev = float("inf"); stall = 0
        self.lbfgs_D_hist = []
        for it in range(outer):   # 外层循环
            if cancel is not None and cancel():
                raise Cancelled("PINN 训练已取消")
            def closure():
                opt.zero_grad()
                mu, sg = self.model(xb, xyb)
                loss = self.loss_fn(mu, sg, yb)
                r = pde_residual(self.model, xp, xyp,
                                 torch.nn.functional.softplus(D),
                                 dmt=self.dmt, ridx=ridx)
                loss = loss + self.args.lam_lbfgs * torch.mean(r ** 2)
                if self.xt_bc is not None and not a.no_bc:
                    py_bc = boundary_grad_y(self.model, self.xt_bc, self.xyt_bc)
                    loss = loss + self.args.lam_lbfgs * torch.mean(py_bc ** 2)
                loss.backward()
                return loss
            loss = opt.step(closure)
            self.lbfgs_D_hist.append(float(torch.nn.functional.softplus(D).detach()))
            if abs(prev - float(loss.detach())) < 1e-8:
                stall += 1
            else:
                stall = 0
            prev = float(loss.detach())
            if stall >= 4:
                break
        self.model.load_state_dict({
            k: vv for k, vv in self.model.state_dict().items()})
        self.D = nn.Parameter(torch.nn.functional.softplus(D).detach())
        self.best_D = float(torch.nn.functional.softplus(D).detach())
        print(f"L-BFGS 精修完成: loss={prev:.4f} D={self.best_D:.4f}")

# ============================== 6. 评估 ==============================
def metrics_pack(yt, yp):
    """点预测指标。

    注意: "相对误差<10%" 是验收比例 (P10_acc), 不是 10 分位绝对误差。
    压力约 32 MPa 时 10% 容差约 3.2 MPa, 因此该指标对模型区分度很低;
    同时给出 AE_P10/P50/P90 (绝对误差分位数) 以便真实比较。
    """
    err = np.abs(yt - yp)
    rel = err / np.maximum(yt, 1e-6) * 100
    return {"MAE (MPa)": float(err.mean()),
            "RMSE (MPa)": float(np.sqrt(mean_squared_error(yt, yp))),
            "相对误差<30%": float(np.mean(rel < 30) * 100),
            "相对误差<20%": float(np.mean(rel < 20) * 100),
            "相对误差<10%": float(np.mean(rel < 10) * 100),
            "AE_P10 (MPa)": float(np.percentile(err, 10)),
            "AE_P50 (MPa)": float(np.percentile(err, 50)),
            "AE_P90 (MPa)": float(np.percentile(err, 90)),
            "误差<1MPa": float(np.mean(err < 1) * 100),
            "误差<2MPa": float(np.mean(err < 2) * 100)}

def predict(model, X, xy, sx, sy):
    dev = model_device(model)
    model.eval()
    with torch.no_grad():
        mu, sg = model(torch.tensor(sx.transform(X), dtype=torch.float32,
                                    device=dev),
                       torch.tensor(xy, dtype=torch.float32, device=dev))
    return (sy.inverse_transform(mu.cpu().numpy()).flatten(),
            sg.cpu().numpy().flatten() * sy.scale_[0])


def predict_tta(model, X, xy, sx, sy, n=20, jitter=0.01):
    """测试时增强: 对输入特征做 n 次高斯抖动预测取平均, 降低噪声与方差"""
    dev = model_device(model)
    model.eval()
    xn = sx.transform(X).astype(np.float32)
    xyn = np.asarray(xy, dtype=np.float32)
    mus = []
    with torch.no_grad():
        for _ in range(n):
            xj = xn + jitter * np.random.randn(*xn.shape).astype(np.float32)
            mu, _ = model(torch.tensor(xj, device=dev),
                          torch.tensor(xyn, device=dev))
            mus.append(sy.inverse_transform(mu.cpu().numpy()).flatten())
    return np.mean(mus, axis=0), np.std(mus, axis=0)



# ============================== 不确定性与工具 ==============================
def weighted_quantile(vals, w, q):
    """加权分位数 """
    o = np.argsort(vals)
    v = vals[o].astype(float)
    ww = np.asarray(w, dtype=float)[o]
    cw = np.cumsum(ww)
    return v[np.searchsorted(cw / cw[-1], q, side="right")]


def conformal_q(res_abs, t, level, aci=False, gamma=0.99):
    """conformal 分位: level=名义覆盖水平(1-alpha); 可选按推进方向指数衰减的加权分位"""
    if not aci:
        return float(np.quantile(res_abs, level))
    tm = np.asarray(t, dtype=float)
    w = np.power(gamma, tm.max() - tm)
    w = w / w.sum()
    return float(weighted_quantile(res_abs, w, level))





# ============================== 7. 预测结果与评价 ==============================
from sklearn.preprocessing import StandardScaler
import argparse
import json


def load_ensemble(tag, input_dim, members=3, device=None):
    dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
    models, Ds = [], []
    for k in range(members):
        p = CACHE / f"ens_member_{tag}_{k}.pt"
        if not p.exists():
            raise FileNotFoundError(f"missing checkpoint: {p}")
        ck = torch.load(p, map_location="cpu", weights_only=False)
        m = ModifiedMLP(input_dim, hidden=ck.get("hidden", 512),
                        depth=ck.get("depth", 6), ff_dim=32, ff_scale=2.0,
                        skip_recent=True)
        m.load_state_dict(ck["sd"])
        m.to(dev).eval()
        models.append(m)
        Ds.append(float(ck.get("D", 0.53)))
    return models, Ds, dev


def ensemble_pde_residual(models, Ds, X, xy, sx, dev):
    Xs = torch.tensor(sx.transform(X), dtype=torch.float32, device=dev)
    xys = torch.tensor(xy, dtype=torch.float32, device=dev)
    Dlist = [torch.tensor(d, device=dev) for d in Ds]
    out = []
    bs = 2000
    with torch.enable_grad():
        for i in range(0, len(Xs), bs):
            xb = xys[i:i + bs].clone().requires_grad_(True)
            ps = [m(Xs[i:i + bs], xb)[0] for m in models]
            p_ens = torch.stack(ps, 0).mean(0)
            g = torch.autograd.grad(p_ens, xb, grad_outputs=torch.ones_like(p_ens),
                                    create_graph=True)[0]
            pt, py = g[:, 0], g[:, 1]
            pyy = torch.autograd.grad(py, xb, grad_outputs=torch.ones_like(py),
                                      create_graph=False)[0][:, 1]
            dmean = torch.stack(Dlist).mean()
            out.append((pt - dmean * pyy).detach().cpu().numpy())
    return np.concatenate(out)


def trainer_kwargs(*, epochs, patience, batch, lr, n_pde, pde_every,
                   lbfgs_outer, device, no_lbfgs=False, train_frac=0.60,
                   history=None, half_w=None):
    """离线脚本 / 平台训练 / bench 共用的 Trainer 参数，避免口径漂移。"""
    kw = dict(epochs=int(epochs), patience=max(1, int(patience)),
              batch=max(1, int(batch)), lr=float(lr),
              hidden=512, depth=6, ff_dim=32, ff_scale=2.0,
              n_pde=max(1, int(n_pde)), pde_every=max(1, int(pde_every)),
              warmup=0, D_init=0.1, bins=10,
              eps0=1e-2, eps_max=1.0, rar_interval=50,
              lam_cap=1e3, loss="pure_mse", huber_delta=1.0,
              no_lbfgs=bool(no_lbfgs), no_causal=False, no_gradnorm=False,
              no_rar=False, skip_recent=True, jitter=0.01,
              lam_fixed=30.0, lam_lbfgs=30.0, device=device,
              lbfgs_outer=max(1, int(lbfgs_outer)),
              no_fluct=True, no_bc=True, dmt_refresh=5,
              train_frac=float(train_frac))
    if history is not None:
        kw["history"] = int(history)
    if half_w is not None:
        kw["half_w"] = int(half_w)
    return kw


def run_bench(data=None, epochs=3, batch=1024, lr=8e-4, n_pde=128,
              pde_every=2, lbfgs_outer=0, device="auto", spacing=None,
              step=None, cache=True):
    """固定轮数测速：只跑 Adam（可选 L-BFGS），不写任何权重。"""
    grid_df, grid, target, stats = preprocess("raw", "causal", data=data,
                                              spacing=spacing, step=step,
                                              cache=cache)
    X, y, rids, cids = build_samples(grid, target)
    xy = coords(rids, cids, *grid.shape)
    train, valid, cal, test = four_way_split(rids, grid.shape[0])
    sx = StandardScaler(); sy = StandardScaler()
    sx.fit(X[train]); sy.fit(y[train].reshape(-1, 1))
    args = argparse.Namespace(**trainer_kwargs(
        epochs=epochs, patience=epochs, batch=batch, lr=lr, n_pde=n_pde,
        pde_every=pde_every, lbfgs_outer=max(1, lbfgs_outer),
        device=device, no_lbfgs=lbfgs_outer <= 0), seed=42)
    torch.manual_seed(args.seed); np.random.seed(args.seed)
    tr = Trainer(args, X, y, xy, train, valid, sx, sy,
                 grid.shape[0], grid.shape[1], rids=rids, clean=grid)
    t0 = time.time()
    tr.train_adam()
    adam_s = time.time() - t0
    lbfgs_s = 0.0
    if not args.no_lbfgs:
        t1 = time.time()
        tr.train_lbfgs()
        lbfgs_s = time.time() - t1
    print(f"bench: grid={grid.shape} samples={len(X)} batch={args.batch} "
          f"n_pde={args.n_pde} pde_every={args.pde_every}")
    print(f"bench: Adam {args.epochs} epoch {adam_s:.2f}s "
          f"({adam_s / max(1, args.epochs):.2f}s/epoch)，"
          f"L-BFGS {lbfgs_s:.2f}s，合计 {adam_s + lbfgs_s:.2f}s")
    return {"adam_seconds": adam_s, "lbfgs_seconds": lbfgs_s,
            "samples": int(len(X)), "batch": int(args.batch),
            "n_pde": int(args.n_pde), "pde_every": int(args.pde_every),
            "epochs": int(args.epochs)}


def run_predict(tag="rawtarget", members=3, device="auto", data=None,
                spacing=None, step=None, prepared=None, cache=True):
    device = None if device == "auto" else device
    if prepared is not None:
        grid_df = prepared.get("grid_df")
        grid = prepared["grid"]
        target = prepared["target"]
        X, y = prepared["X"], prepared["y"]
        rids, cids = prepared["rids"], prepared["cids"]
        xy = prepared["xy"]
    else:
        grid_df, grid, target, _ = preprocess("raw", "causal", data=data,
                                              spacing=spacing, step=step,
                                              cache=cache)
        X, y, rids, cids = build_samples(grid, target)
        xy = coords(rids, cids, *grid.shape)
    train, valid, cal, test = four_way_split(rids, grid.shape[0])
    audit = audit_no_leakage(grid, target, X, y, rids, cids,
                             train, valid, cal, test)
    hard = ["target_matches_field", "input_rows_strictly_before_target",
            "input_window_matches_past", "train_test_rows_disjoint", "split_order"]
    if not all(audit[k] for k in hard):
        raise RuntimeError("data-leakage audit failed")

    sx = StandardScaler(); sy = StandardScaler()
    sx.fit(X[train]); sy.fit(y[train].reshape(-1, 1))
    models, Ds, dev = load_ensemble(tag, X.shape[1], members, device)

    test_mus, cal_mus = [], []
    for m in models:
        tmu, _ = predict(m, X[test], xy[test], sx, sy)
        cmu, _ = predict(m, X[cal], xy[cal], sx, sy)
        test_mus.append(tmu); cal_mus.append(cmu)
    test_mus = np.array(test_mus); cal_mus = np.array(cal_mus)
    mu_ens = test_mus.mean(0)
    cal_mu = cal_mus.mean(0)
    y_te = y[test]

    metrics = metrics_pack(y_te, mu_ens)
    q_static = conformal_q(np.abs(y[cal] - cal_mu), rids[cal].astype(float),
                           0.80, aci=False)
    q_aci = conformal_q(np.abs(y[cal] - cal_mu), rids[cal].astype(float),
                        0.80, aci=True, gamma=0.99)
    lo, hi = mu_ens - q_aci, mu_ens + q_aci
    picp = float(np.mean((y_te >= lo) & (y_te <= hi)) * 100)
    mpiw = float(np.mean(hi - lo))

    res = ensemble_pde_residual(models, Ds, X[test], xy[test], sx, dev)
    A = grid.shape[0] * GRID_DISTANCE
    pde_rms = float(np.sqrt(np.mean(res ** 2)) / A)
    rows = rids[test]
    row_means = np.array([res[rows == r].mean() for r in np.unique(rows)])
    row_rms = float(np.sqrt(np.mean(row_means ** 2)) / A)

    err = np.abs(y_te - mu_ens)
    rel = err / np.maximum(y_te, 1e-6) * 100
    df = pd.DataFrame({
        "sample_index": np.arange(len(y_te)),
        "advance_row": rids[test].astype(int),
        "face_position_index": cids[test].astype(int),
        "advance_distance_m": grid_df.index.to_numpy(dtype=float)[rids[test]].round(3),
        "face_position_m": grid_df.columns.to_numpy(dtype=float)[cids[test]].round(3),
        "measured_pressure_MPa": np.round(y_te, 4),
        "predicted_pressure_MPa": np.round(mu_ens, 4),
        "interval_lower_80_MPa": np.round(lo, 4),
        "interval_upper_80_MPa": np.round(hi, 4),
        "abs_error_MPa": np.round(err, 4),
        "relative_error_pct": np.round(rel, 3),
    })
    csv_path = OUT / "mining_pressure_predictions.csv"
    xlsx_path = OUT / "mining_pressure_predictions.xlsx"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_excel(xlsx_path, index=False)
    np.savez_compressed(
        CACHE / f"ens_eval_{tag}.npz",
        y_test=y_te, mu_ens=mu_ens, test_mus=test_mus,
        y_cal=y[cal], cal_mus=cal_mus, cal_mu=cal_mu,
        rids_test=rids[test], cids_test=cids[test],
        grid_index=grid_df.index.to_numpy(dtype=float),
        grid_cols=grid_df.columns.to_numpy(dtype=float),
        rids_cal=rids[cal], cids_cal=cids[cal],
        Ds=np.array(Ds), q_static80=q_static, q_aci80=q_aci,
        pde_rms_ensemble=pde_rms, rowmean_rms=row_rms,
        res_test=res, row_means=row_means,
        target_mode=np.array("raw"), input_mode=np.array("causal"),
    )
    summary = {
        "protocol": "raw target, causal input, 8x5, lambda_fixed=30, warmup=0",
        "members": members,
        "metrics": {k: float(v) for k, v in metrics.items()},
        "PICP_aci80": picp, "MPIW_aci80": mpiw,
        "D_members": [float(d) for d in Ds],
        "pde_residual_rms": pde_rms,
        "rowmean_residual_rms": row_rms,
    }
    (OUT / "metrics.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 测试集指标 ===")
    for k, v in metrics.items():
        print(f"{k}: {v:.4f}")
    print(f"PICP(ACI 80%): {picp:.1f}% | MPIW: {mpiw:.3f} MPa")
    print(f"PDE residual RMS: {pde_rms:.3e} MPa/m | row-mean: {row_rms:.3e}")
    print("\nsaved:", csv_path)
    print("saved:", xlsx_path)
    print("saved:", OUT / "metrics.json")


def _resolve_jobs(jobs, members):
    """离线成员并行数：0=按 CPU 自动，显式值不超过成员数。"""
    members = max(1, int(members))
    jobs = int(jobs or 0)
    if jobs > 0:
        return max(1, min(jobs, members))
    cpu = os.cpu_count() or 4
    return max(1, min(members, cpu // 4))


def _train_member(payload):
    """模块级成员训练入口：可被 ProcessPoolExecutor（spawn）pickle。"""
    threads = int(payload.get("threads") or 0)
    if threads > 0:
        torch.set_num_threads(threads)
    a = argparse.Namespace(**payload["args"])
    torch.manual_seed(a.seed); np.random.seed(a.seed)
    X, y, xy = payload["X"], payload["y"], payload["xy"]
    tr = Trainer(a, X, y, xy, payload["train"], payload["valid"],
                 payload["sx"], payload["sy"], payload["n_adv"], payload["n_len"],
                 rids=payload["rids"], clean=payload["grid"])
    tr.train_adam()
    if not a.no_lbfgs:
        tr.train_lbfgs()
    mask = payload["test"]
    mu = predict(tr.model, X[mask], xy[mask], payload["sx"], payload["sy"])[0]
    return {
        "sd": {k: v.detach().cpu().clone() for k, v in tr.model.state_dict().items()},
        "seed": int(a.seed), "hidden": int(a.hidden), "depth": int(a.depth),
        "D": float(tr.best_D), "hist": tr.hist, "mu_test": mu,
    }


def run_train(tag="rawtarget", members=3, epochs=60, seed0=42,
              device="auto", overwrite=False, patience=20, data=None,
              n_pde=128, lbfgs_outer=5, spacing=None, step=None,
              batch=1024, lr=8e-4, pde_every=2, cache=True, jobs=0):
    grid_df, grid, target, stats = preprocess("raw", "causal", data=data,
                                              spacing=spacing, step=step,
                                              cache=cache)
    print(f"data={data or FILE_PATH} grid={grid.shape} "
          f"spacing={stats['grid_length']:.3f} step={stats['grid_distance']:.3f}")
    X, y, rids, cids = build_samples(grid, target)
    xy = coords(rids, cids, *grid.shape)
    train, valid, cal, test = four_way_split(rids, grid.shape[0])
    audit = audit_no_leakage(grid, target, X, y, rids, cids,
                             train, valid, cal, test)
    print("leakage audit:", audit)
    hard = ["target_matches_field", "input_rows_strictly_before_target",
            "input_window_matches_past", "train_test_rows_disjoint", "split_order"]
    if not all(audit[k] for k in hard):
        raise RuntimeError("data-leakage audit failed")
    sx = StandardScaler(); sy = StandardScaler()
    sx.fit(X[train]); sy.fit(y[train].reshape(-1, 1))

    base = trainer_kwargs(epochs=epochs, patience=patience, batch=batch, lr=lr,
                          n_pde=n_pde, pde_every=pde_every,
                          lbfgs_outer=lbfgs_outer, device=device, train_frac=0.60)
    pending = []
    for k in range(int(members)):
        ck_file = CACHE / f"ens_member_{tag}_{k}.pt"
        if ck_file.exists() and not overwrite:
            print(f"member {k}: exists, skip (use --overwrite to retrain)")
            continue
        pending.append(k)
    if pending:
        jobs = _resolve_jobs(jobs, len(pending))
        threads = max(1, (os.cpu_count() or 4) // jobs) if jobs > 1 else 0
        payloads = [{
            "args": {**base, "seed": int(seed0) + k},
            "X": X, "y": y, "xy": xy, "train": train, "valid": valid,
            "rids": rids, "grid": grid, "sx": sx, "sy": sy,
            "n_adv": grid.shape[0], "n_len": grid.shape[1],
            "test": test, "threads": threads,
        } for k in pending]
        print(f"并行训练 {len(pending)} 个成员：jobs={jobs}"
              + (f"，每进程 {threads} 线程" if threads else ""))
        if jobs > 1 and len(pending) > 1:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(max_workers=jobs,
                                     mp_context=mp.get_context("spawn")) as pool:
                results = list(pool.map(_train_member, payloads))
        else:
            results = [_train_member(payload) for payload in payloads]
        for k, res in zip(pending, results):
            ck_file = CACHE / f"ens_member_{tag}_{k}.pt"
            torch.save({"sd": res["sd"], "seed": res["seed"],
                        "hidden": res["hidden"], "depth": res["depth"],
                        "D": res["D"], "hist": res["hist"]}, ck_file)
            m = metrics_pack(y[test], res["mu_test"])
            print(f"member {k} seed={res['seed']}: MAE={m['MAE (MPa)']:.4f} "
                  f"RMSE={m['RMSE (MPa)']:.4f} D={res['D']:.4f}")
    run_predict(tag, members, device,
                prepared={"grid_df": grid_df, "grid": grid, "target": target,
                          "X": X, "y": y, "rids": rids, "cids": cids, "xy": xy})


def train_from_grid(grid, target, geometry, members=3, epochs=200, seed0=42,
                    device="cpu", log=print, progress=None, train_frac=0.60, cancel=None,
                    patience=20, n_pde=128, lbfgs_outer=5, no_lbfgs=False,
                    batch=1024, lr=8e-4, pde_every=2,
                    base_members=None, scalers=None):
    """在给定网格上训练 PINN 集成，返回 (members, sx, sy, q, metrics, info)。

    平台按面训练入口；不读写 algorithms/pinn/artifacts/cache，也不依赖固定 40109 xlsx。
    ``base_members`` 非空时从已有成员权重热启动（finetune / light refit），
    ``scalers`` 可复用冠军版本的标准化器，避免权重语义漂移。
    """
    train_start = time.time()
    try:
        threads = int(os.environ.get("YYZJ_TRAIN_THREADS", "0"))
        if threads > 0:
            torch.set_num_threads(threads)
    except (TypeError, ValueError):
        pass
    history = int(geometry.history)
    half_w = int(geometry.half_w)
    X, y, rids, cids = build_samples(grid, target, history=history, half_w=half_w)
    if len(X) == 0:
        raise RuntimeError(f"PINN 训练样本为空：网格 {grid.shape}，history={history}，half_w={half_w}")
    xy = coords(rids, cids, *grid.shape)
    train, valid, cal, test = four_way_split(rids, grid.shape[0], history)
    audit = audit_no_leakage(grid, target, X, y, rids, cids, train, valid, cal, test,
                             history=history, half_w=half_w)
    hard = ["target_matches_field", "input_rows_strictly_before_target",
            "input_window_matches_past", "train_test_rows_disjoint", "split_order"]
    if not all(audit[k] for k in hard):
        raise RuntimeError(f"PINN 数据泄漏审计失败：{audit}")
    if not (train.any() and valid.any() and cal.any() and test.any()):
        raise RuntimeError(f"PINN 时间切分样本不足：{audit}")

    sx = sy = None
    if scalers is not None:
        bsx, bsy = scalers
        try:
            reuse = int(getattr(bsx, "n_features_in_", -1)) == int(X.shape[1])
        except (TypeError, ValueError):
            reuse = False
        if reuse:
            sx, sy = bsx, bsy
            log("PINN 复用冠军版本标准化器")
        else:
            # 特征维度不一致时不能热启动，回退为从头训练
            base_members = None
    if sx is None:
        sx, sy = StandardScaler(), StandardScaler()
        sx.fit(X[train]); sy.fit(y[train].reshape(-1, 1))
    base = trainer_kwargs(
        epochs=epochs, patience=patience, batch=batch, lr=lr, n_pde=n_pde,
        pde_every=pde_every, lbfgs_outer=lbfgs_outer, device=device,
        no_lbfgs=no_lbfgs, train_frac=train_frac, history=history, half_w=half_w)
    members_out = []
    for k in range(int(members)):
        if cancel is not None and cancel():
            raise Cancelled("PINN 训练已取消")
        if progress is not None:
            progress("member_start", k + 1, int(members), None)
        a = argparse.Namespace(**base, seed=int(seed0) + k)
        torch.manual_seed(a.seed); np.random.seed(a.seed)
        tr = Trainer(a, X, y, xy, train, valid, sx, sy,
                     grid.shape[0], grid.shape[1], rids=rids, clean=grid)
        ref = base_members[k] if (base_members and k < len(base_members)) else None
        if ref is not None:
            try:
                tr.model.load_state_dict(ref["sd"])
            except Exception as exc:
                log(f"PINN 成员 {k + 1} 已有权重不兼容，改为从头训练：{exc}")
            else:
                d0 = float(ref.get("D") or 0.0)
                if d0 > 0:
                    with torch.no_grad():
                        tr.D.copy_(torch.full_like(tr.D, float(np.log(d0 + 1e-6))))
                log(f"PINN 成员 {k + 1} 从已有权重热启动")
        tr.train_adam(progress=(lambda ep, total, val: (
            progress("epoch", k + 1, int(members), {"epoch": int(ep), "epochs": int(total), "val": val})
            if progress is not None else None)), cancel=cancel)
        if not a.no_lbfgs:
            tr.train_lbfgs(cancel=cancel)
        members_out.append({
            "sd": {kk: vv.detach().cpu().clone() for kk, vv in tr.model.state_dict().items()},
            "hidden": int(a.hidden), "depth": int(a.depth), "D": float(tr.best_D),
            "seed": int(a.seed), "input_dim": int(X.shape[1]),
        })
        log(f"PINN 成员 {k + 1}/{members} 完成，D={tr.best_D:.4f}")
        if progress is not None:
            progress("member_done", k + 1, int(members), None)
        del tr

    # 集成预测 + 校准
    def _predict(Xin, xin):
        mus = []
        for m in members_out:
            model = ModifiedMLP(int(m["input_dim"]), hidden=int(m["hidden"]),
                                depth=int(m["depth"]), ff_dim=32, ff_scale=2.0,
                                skip_recent=True, half_w=half_w)
            model.load_state_dict(m["sd"])
            model.eval()
            mu, _ = predict(model, Xin, xin, sx, sy)
            mus.append(mu)
        return np.mean(mus, axis=0)

    cal_mu = _predict(X[cal], xy[cal])
    q = float(conformal_q(np.abs(y[cal] - cal_mu), rids[cal].astype(float),
                          0.80, aci=True, gamma=0.99))
    test_mu = _predict(X[test], xy[test])
    metrics = metrics_pack(y[test], test_mu)
    info = {
        "q": q,
        "metrics": {"holdout_mae": metrics["MAE (MPa)"],
                    "holdout_rmse": metrics["RMSE (MPa)"],
                    "holdout_p10": metrics["相对误差<10%"],
                    "holdout_p20": metrics["相对误差<20%"]},
        "members": int(members), "history": history, "half_w": half_w,
        "epochs": int(epochs), "patience": int(patience),
        "n_pde": int(n_pde), "pde_every": int(pde_every),
        "batch": int(batch), "lr": float(lr),
        "lbfgs_outer": int(lbfgs_outer),
        "no_lbfgs": bool(no_lbfgs), "warm_start": bool(base_members),
        "train_seconds": round(time.time() - train_start, 2),
        "train_rows": int(grid.shape[0]),
        "grid_distance": float(geometry.advance_step_m),
        "grid_length": float(geometry.support_spacing_m),
        "support_spacing_m": float(geometry.support_spacing_m),
        "advance_step_m": float(geometry.advance_step_m),
        "n_supports": int(grid.shape[1]),
        "audit": {k: (bool(v) if isinstance(v, (bool, np.bool_)) else v) for k, v in audit.items()},
    }
    return members_out, sx, sy, q, metrics, info


def main():
    ap = argparse.ArgumentParser(description="PINN single-file train/predict/evaluation")
    ap.add_argument("--mode", choices=["predict", "train", "bench"], default="predict")
    ap.add_argument("--tag", default="rawtarget")
    ap.add_argument("--data", default=FILE_PATH,
                    help="宽表或长表历史数据路径（默认 40109 宽表）")
    ap.add_argument("--spacing", type=float, default=None,
                    help="支架间距 m（宽表无法推断时使用）")
    ap.add_argument("--step", type=float, default=None,
                    help="每刀推进距离 m（宽表无法推断时使用）")
    ap.add_argument("--members", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--patience", type=int, default=20)
    ap.add_argument("--batch", type=int, default=1024)
    ap.add_argument("--lr", type=float, default=8e-4)
    ap.add_argument("--n-pde", type=int, default=128, help="PDE 配点数")
    ap.add_argument("--pde-every", type=int, default=2,
                    help="PDE 残差每多少步计算一次（1=每步）")
    ap.add_argument("--lbfgs-outer", type=int, default=5, help="L-BFGS 外层轮数")
    ap.add_argument("--bench-epochs", type=int, default=3, help="bench 模式轮数")
    ap.add_argument("--bench-lbfgs-outer", type=int, default=0,
                    help="bench 模式 L-BFGS 外层轮数（0=不测）")
    ap.add_argument("--no-cache", action="store_true", help="忽略预处理缓存")
    ap.add_argument("--jobs", type=int, default=0,
                    help="离线成员并行进程数（0=自动，平台 worker 内始终为 1）")
    ap.add_argument("--seed0", type=int, default=42)
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--overwrite", action="store_true",
                    help="retrain even if checkpoints exist")
    args = ap.parse_args()
    if args.mode == "train":
        run_train(args.tag, args.members, args.epochs, args.seed0,
                  args.device, args.overwrite, patience=args.patience,
                  data=args.data, n_pde=args.n_pde,
                  lbfgs_outer=args.lbfgs_outer,
                  spacing=args.spacing, step=args.step,
                  batch=args.batch, lr=args.lr, pde_every=args.pde_every,
                  cache=not args.no_cache, jobs=args.jobs)
    elif args.mode == "bench":
        run_bench(data=args.data, epochs=args.bench_epochs, batch=args.batch,
                  lr=args.lr, n_pde=args.n_pde, pde_every=args.pde_every,
                  lbfgs_outer=args.bench_lbfgs_outer, device=args.device,
                  spacing=args.spacing, step=args.step,
                  cache=not args.no_cache)
    else:
        run_predict(args.tag, args.members, args.device, data=args.data,
                    spacing=args.spacing, step=args.step,
                    cache=not args.no_cache)


if __name__ == "__main__":
    main()
