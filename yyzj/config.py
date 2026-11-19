"""从中心配置库构造运行配置。

配置优先级（后者覆盖前者）：
    代码默认值（本文件各 dataclass） < `config/yyzj.db` 的 global_config < load_config(overrides=...)
    工作面字段来自 `faces` 表。

开发阶段不再读取任何 TOML 文件。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path

from yyzj.config_store import ConfigStore, default_config_db

ROOT = Path(__file__).resolve().parent.parent

_log = logging.getLogger("yyzj.config")
_STATE_REBASED: set[str] = set()      # 已提示过“状态路径已改用当前目录”的工作面（load_config 会被周期性调用）


def _norm(p: Path) -> str:
    return os.path.normcase(str(p.resolve()))


def _is_inside(path: Path, parent: Path) -> bool:
    child, base = _norm(path), _norm(parent)
    return child == base or child.startswith(base + os.sep)


def portable_path(path: str | os.PathLike, base_dir: Path) -> str:
    """在 base_dir 之内的路径写成相对路径（正斜杠）：整目录拷贝到别的盘符/目录后仍然有效；
    base_dir 之外的保持绝对路径（用户明确配置的外部目录）。"""
    p = Path(path)
    if p.is_absolute() and _is_inside(p, base_dir):
        return Path(os.path.relpath(_norm(p), _norm(base_dir))).as_posix()
    return str(path) if p.is_absolute() else p.as_posix()


def normalize_state_path(state: str, face_id: str, workspaces_dir: Path, base_dir: Path) -> str:
    """识别 state 路径规范化。

    以前创建工作面时把 state 存成绝对路径（D:\\...\\var\\faces\\<id>\\recognizer_state.json）。
    整目录拷贝到新位置后，库里仍指向旧位置：识别状态读不到（刀号/预热窗口丢失）或写进旧目录。
    这里把“指向别处、但文件名与工作面目录都对得上默认位置”的旧绝对路径改用当前工作区下的默认位置；
    用户明确配置的其它绝对路径保持不变。结果能相对 base_dir 表示就用相对路径。
    """
    if not state:
        return state
    p = Path(state)
    if p.is_absolute() and not _is_inside(p, workspaces_dir) \
            and p.parts[-2:] == (face_id, "recognizer_state.json"):
        if face_id not in _STATE_REBASED:
            _STATE_REBASED.add(face_id)
            _log.warning("工作面 %s 的识别 state 路径 %s 不在当前工作区内（项目目录可能被整体拷贝），"
                         "已改用 %s", face_id, state, workspaces_dir / face_id / "recognizer_state.json")
        p = workspaces_dir / face_id / "recognizer_state.json"
    return portable_path(p, base_dir)
FACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class AppCfg:
    """多工作面运行参数。"""

    # 前端/API 未显式传 face 时使用的工作面 id；空=排序后的第一个
    default_face: str = ""
    # OPC 连接模式：all=启动时连接所有工作面；active=只连接当前工作面，
    # 切换工作面时由 /faces/activate 停止旧连接、启动新连接。
    opc_mode: str = "all"


@dataclass
class FaceCfg:
    """工作面基本信息与几何参数。"""

    # 工作面标识，写入 cuts.face_id / model_versions.face_id；只用于 URL/WS/目录
    id: str = ""
    # 界面显示名称，可用中文
    name: str = ""
    # 液压支架数量；创建时必须 > 0，且与宽表支架列数、OPC index 范围一致
    n_supports: int = 0
    # 每刀推进距离（米），用于根据上一刀位置推算下一刀目标位置
    step_m: float = 0.0
    # 相邻支架间距（米/架）；宽表无法推断，长表可推断，训练前必须解析完成
    support_spacing_m: float | None = None
    # 工作面长度（米）；为空时由 n_supports * support_spacing_m 推导
    face_length_m: float | None = None
    # 最近一次历史导入的来源文件名；仅作展示与追溯，不再是运行必需文件。
    # 历史数据以本地库 cuts 表为唯一真相源（见 docs/历史数据入库.md）。
    history_xlsx: str = ""
    # 名义单刀周期（分钟）；历史表缺少进刀时间时用它计算 dt，替代“中位数兜底”
    nominal_cut_minutes: float = 90.0


@dataclass
class PathsCfg:
    """运行数据目录。"""

    # 单工作面兼容模式下的运行目录；多工作面使用 workspaces_dir
    var_dir: str = "var"
    # 每个工作面的独立工作区：<workspaces_dir>/<face_id>/
    workspaces_dir: str = "var/faces"


@dataclass
class CleanCfg:
    """传感器读数清洗口径。"""

    # 传感器约定的无效值；质检 invalid 规则按此判断，over_range 的下界也使用它
    invalid_value: float = -1.0
    # 低于该值（MPa）视为移架/未初撑；训练目标与预测评分都跳过这些读数
    min_valid_mpa: float = 5.0
    # 高于该值（MPa）视为超量程；质检 over_range 与预测评分上界使用它
    max_valid_mpa: float = 60.0


@dataclass
class AlertsCfg:
    """预警阈值初始值。"""

    # 预警阈值（MPa）；作为默认值使用，大屏修改后以 settings 表为准
    warn_mpa: float = 35.0
    # 危险阈值（MPa）；必须大于 warn_mpa；同样大屏修改后以 settings 表为准
    danger_mpa: float = 38.0


@dataclass
class SourceCfg:
    """工作面数据源：只支持 OPC UA（现场实时或 OPC mock）。

    历史数据只在上传时一次性写入 cuts，不再保留 xlsx 运行副本。
    """

    type: str = "opcua"
    # OPC UA 服务端地址，例如 opc.tcp://192.168.54.22:60020
    url: str = ""
    # 自定义命名空间索引
    namespace_index: int = 2
    # 连接/请求超时（秒）
    timeout_seconds: float = 15.0
    # string / browse；现场使用字符串 NodeId
    node_id_mode: str = "string"
    # 字符串 NodeId 模板，支持 {namespace}/{index}/{point_id}
    node_id_template: str = "ns={namespace};s=shields/{index}/sensor/{point_id}"
    # 支架编号范围（含首尾）
    index_start: int = 1
    index_end: int = 172
    index_step: int = 1
    # 点位中文名列表
    points: list = field(default_factory=lambda: ["左前立柱压力", "右前立柱压力"])
    # 点位中文名 -> NodeId 后缀
    point_ids: dict = field(default_factory=dict)
    # 服务端刷新/采集周期（秒）
    refresh_seconds: float = 60.0
    # 原始分钟证据（opc_minutes）保留天数；每面可配，见 ingest/opcua/loop.py
    minutes_keep_days: int = 90
    # 仅 mock/测试：每轮给采集时间前进的秒数；0=使用真实当前时间
    time_step_seconds: float = 0.0
    # 仅 mock 演示面：演示出刀间隔（秒，mock 每刀保持多久）；0=不是演示面。
    # 设置后采集周期、业务时钟步进由 yyzj/ingest/demo_pace.py 推算，time_step_seconds 不再生效。
    demo_cut_seconds: float = 0.0
    # 仅 mock 演示面：业务时间里的刀间隔（秒）；0=取该面历史刀间隔中位数
    demo_interval_seconds: float = 0.0
    # 数据来源标记：opcua / mock；写入 cuts.source
    tag: str = "opcua"
    # 是否启用该面的 OPC 采集任务
    enabled: bool = True
    # OPC 安全策略：None / Basic128Rsa15 / Basic256 / Basic256Sha256 ...
    security_policy: str = "None"
    # OPC 用户名/密码（仅用于客户端身份认证；密码不在接口中回显）
    username: str = ""
    password: str = ""
    # 是否已完成首页的“配置 OPC”步骤；旧配置缺少该字段时按已完成处理
    configured: bool = True


@dataclass
class RecognizerCfg:
    """OPC UA 切刀识别内核参数。

    模型路径不再按面配置：运行时由 ``recognizer.registry.resolve_model``
    解析为“面启用版本 → 识别器自带的内置模型”。
    """

    # 识别器 ID：顶层 recognizers/ 下的目录名（如 40180-20261108）。
    # 旧配置没有该字段时按 40180-20261108 处理。
    id: str = "40180-20261108"
    # 识别状态文件；相对项目根目录
    state: str = ""
    # 判断周期（分钟），必须能整除 60，且与模型训练周期一致
    decision_minutes: int = 5
    # 第一条输出候选刀的相对刀号
    start_cut: int = 1
    # 第一条输出刀之前的累计推进距离（米）
    base_distance_m: float = 0.0
    # 检修时段（小时，左闭右开）
    maintenance_start_hour: int = 8
    maintenance_end_hour: int = 16
    # 预处理口径：必须与模型训练时一致
    pressure_min: float = 0.0
    pressure_max: float = 85.0
    fill_value: float = 30.0
    # 判定口径：None 表示使用模型文件内置值
    threshold: float | None = None
    min_gap_bins: int | None = None
    valid_ratio_min: float | None = None


@dataclass
class RecognizerTrainCfg:
    """按面训练识别模型的门槛与超参数。"""

    # 训练最低确认刀数；低于该值不训练
    min_cuts: int = 50
    # 训练最低有效分钟数据天数
    min_days: int = 3
    # 50–100 刀之间标注“样本偏少，结论仅供参考”
    warn_below_cuts: int = 100
    # 留作回放对比的时间比例（按时间顺序取后 20%）
    holdout_ratio: float = 0.2
    # ExtraTrees 树数量
    n_estimators: int = 300
    # ExtraTrees 最大深度；None/0 表示不限制
    max_depth: int = 18
    # 每个面保留的识别模型版本数（另加当前启用版本）
    keep_versions: int = 5


@dataclass
class FaceProfile:
    """一个工作面的完整配置（来自配置库 faces + face_config 表）。"""

    face: FaceCfg
    source: SourceCfg
    recognizer: RecognizerCfg | None = None
    algorithms: list[str] | None = None
    # 按面算法参数覆盖：clean/train/lightgbm/pinn/pb_hgb
    overrides: dict[str, dict] = field(default_factory=dict)
    # 创建闭环状态：draft/configuring/history_ready/training/ready/failed
    onboarding: str = "draft"
    onboarding_reason: str = ""
    history_meta: dict = field(default_factory=dict)
    revision: int = 0


@dataclass
class AlgorithmCfg:
    """算法启用开关（[algorithm]）。

    服务只加载启用集合内的算法，大屏的勾选列表也直接来自这里。
    """

    # 随机森林–长短期记忆网络堆叠集成回归模型
    RF_LSTM: bool = True
    # 轻量级梯度提升树
    LightGBM: bool = True
    # 物理信息神经网络
    PINN: bool = True
    # 物理基线（EWMA）+ HGB 残差修正模型
    PB_HGB: bool = True
    # 顶层预测/告警/评分使用的主算法；未启用时自动回退到第一个启用算法
    primary: str = "RF_LSTM"

    def resolved(self) -> list[str]:
        """按固定顺序解析出启用的算法名（未去重、未校验注册表）。"""
        return [name for name in ("RF_LSTM", "LightGBM", "PB_HGB", "PINN")
                if getattr(self, name, False)]


@dataclass
class LightGbmCfg:
    """LightGBM 按工作面可覆盖参数。"""

    # 时序滞后步数；默认 30
    lag_steps: int = 30
    # 原始压力有效下限（MPa）；低于该值视为无效
    valid_min: float = 10.0
    # 滚动统计窗口（刀）
    roll_windows: list[int] = field(default_factory=lambda: [5, 10, 20, 50])


@dataclass
class PinnCfg:
    """PINN 按工作面可覆盖参数。"""

    # 历史窗口刀数；首版保持 8
    history: int = 8
    # 横向半窗口（支架数）；首版保持 2
    half_w: int = 2
    # 集成成员数；默认 1（CPU 上优先速度，可在工作面算法参数中调大）
    members: int = 1
    # 每个成员的训练轮数；默认 50
    epochs: int = 50
    # Adam 早停耐心（轮）；默认 20
    patience: int = 20
    # finetune 时从冠军权重微调的轮数
    finetune_epochs: int = 8
    # PDE 配点数（Adam 与 L-BFGS 共用）
    n_pde: int = 128
    # PDE 残差每多少步计算一次（1=每步都算）
    pde_every: int = 2
    # 训练批大小
    batch: int = 1024
    # 学习率；batch 翻倍时按线性缩放
    lr: float = 8e-4
    # L-BFGS 外层轮数；finetune 时自动降到 2
    lbfgs_outer: int = 5
    # 训练通过后的补训策略：none=不补训（默认，省一半时间），light=全量补几轮
    refit: str = "none"
    # light 补训轮数
    refit_epochs: int = 3
    # 按面训练最低审核通过刀数
    min_cuts: int = 100
    # 训练设备：cpu / cuda / auto
    device: str = "cpu"
    # 仅迁移旧 40109 预训练包时置 True；新工作面必须按面训练
    migrate_pretrained: bool = False


@dataclass
class PbHgbCfg:
    """物理基线（EWMA）+ HGB 残差修正模型（PB_HGB）的参数。"""

    # 物理基线 EWMA 半衰期（刀）；22 刀约一个来压周期
    half_life: float = 22.0
    # HGB 学习率
    hgb_learning_rate: float = 0.08
    # HGB 最大迭代轮数
    hgb_max_iter: int = 200
    # HGB 单棵树最大叶子数
    hgb_max_leaf_nodes: int = 31
    # HGB 叶子最少样本数
    hgb_min_samples_leaf: int = 40
    # HGB L2 正则强度
    hgb_l2: float = 1.0
    # 区间下分位
    low_quantile: float = 0.1
    # 区间上分位
    high_quantile: float = 0.9
    # 共形校准常数（MPa）；None 表示按验证段自动计算
    conformal_q: float | None = None


@dataclass
class ReviewCfg:
    """单刀质检与审核流程参数（规则实现见 yyzj/core/quality.py）。"""

    # 审核模式初始值：hybrid=质检异常才需人工，manual=全部人工；大屏修改后以 settings 表为准
    default_mode: str = "hybrid"
    # 无效读数（None 或 invalid_value）占比超过该值时，整刀拦截（invalid）转待审
    max_invalid_ratio: float = 0.08
    # 超出 [invalid_value, max_valid_mpa] 的读数个数超过该值时，整刀拦截（over_range）转待审
    max_over_range: int = 8
    # 连续 N 刀读数完全相同视为卡死，自动剔除对应支架；设为 1 可关闭该规则
    stuck_cuts: int = 3
    # 与上一刀相比变化超过该值（MPa）时，自动剔除对应支架；调大可减少误剔
    jump_mpa: float = 15.0
    # 自动剔除的支架占比超过该值时，升级为整刀拦截（excluded）转待审
    max_excluded_ratio: float = 0.15
    # 软升级线：自动剔除占比超过该值（但仍低于 max_excluded_ratio）时，hybrid 也转待审；
    # 不改变 quality.py 的拦截规则，只影响审核状态
    upgrade_excluded_ratio: float = 0.08
    # 正常刀确定性抽样进待审的比例；0 关闭，1 全部抽样。按 cut_no 的哈希判定，重放结果一致
    sample_rate: float = 0.04
    # 连续多刀实测 MAE 高于“沿用上一刀”基线时，是否把当刀自动升级为待审
    escalate_on_regression: bool = True
    # 单支架预测值与实测值偏差超过该值（MPa）的个数达到 dev_supports 时，自动升级为待审
    dev_mpa: float = 4.0
    # 偏差升级所需的支架数；0 关闭该规则
    dev_supports: int = 12
    # 待审积压告警阈值：待审刀数达到该值后在大屏标红，并推送一次积压告警
    pending_block_alert: int = 50


@dataclass
class TrainCfg:
    """训练、验证与模型上线策略参数。"""

    # 特征回看刀数（每刀使用过去多少刀的历史）；会随模型包保存，修改后需重新训练
    lags: int = 5
    # 新增审核通过刀数达到该值时触发一次自动增量训练
    train_every_n_cuts: int = 30
    # 验证窗口刀数；窗口必须完整落在当前 active 模型训练截止之后，比较才有意义
    holdout_cuts: int = 30
    # bootstrap 时留作离线测试集的比例（0–1）
    bootstrap_holdout_ratio: float = 0.2
    # 只使用最近 N 刀训练；0 表示使用全部历史数据
    train_window_cuts: int = 0
    # 距上次非 rejected 的全量训练超过该小时数，且新增数据达到阈值时，触发全量重训
    full_retrain_hours: float = 24.0
    # 自动训练被驳回/失败后的重试退避（分钟）：第 k 次连续驳回或失败后等 base × 2^(k-1)，最长 24 小时
    retry_backoff_minutes: float = 30.0
    # 已结束的训练任务记录与日志保留天数（另外始终保留最近 50 个）；0 表示不清理
    job_keep_days: float = 30.0
    # 挑战者连续通过后是否自动上线；False 时停留在 candidate，需在大屏手动上线
    auto_promote: bool = True
    # 挑战者 MAE 允许比当前冠军差的比例（0.02 = 2%）
    promote_tolerance: float = 0.02
    # 同一冠军 + 同一训练方式需连续通过的轮数
    promote_min_rounds: int = 2
    # 挑战者需比“沿用上一刀”基线至少好多少比例（0.03 = 3%）
    baseline_margin: float = 0.03
    # LSTM 隐藏层单元数；会随模型包保存，修改后需重新训练
    lstm_units: int = 32
    # 全量训练时 LSTM 的训练轮数
    lstm_epochs: int = 30
    # 增量训练时在当前模型权重上微调的轮数
    finetune_epochs: int = 3
    # 训练完成后用全部训练数据补训 LSTM 的轮数
    refit_epochs: int = 2
    # 训练批大小
    batch_size: int = 256
    # 随机森林树数量
    rf_trees: int = 150
    # 随机森林最大深度
    rf_max_depth: int = 14
    # 训练器守护进程轮询任务队列/自动触发条件的间隔（秒）
    poll_seconds: float = 5.0
    # serve 启动时是否自动拉起 trainer 子进程
    auto_start_trainer: bool = True
    # 全局同时训练的算法进程上限（2 个面 × 4 个算法 = 8）
    max_parallel_algorithms: int = 8
    # 同时执行的面级任务数；每个任务内部再按算法并行
    max_parallel_jobs: int = 4
    # 按 CPU 核数和可用内存自适应下调实际并发；False 时强制使用上面两项
    parallel_adaptive: bool = True
    # True=算法并行；False=同一任务内算法逐个串行训练（默认串行）
    parallel_training: bool = False


@dataclass
class ServerCfg:
    """大屏与 HTTP API 服务参数。"""

    # 监听地址；仅本机访问用 127.0.0.1，内网共享改 0.0.0.0
    host: str = "127.0.0.1"
    # 监听端口
    port: int = 8000
    # CORS 白名单；空列表表示只允许同源访问，前后端分离调试时可加入前端地址
    allowed_origins: list = field(default_factory=list)


@dataclass
class Config:
    """完整配置对象；各分组与 config.toml 中的同名 section 一一对应。"""

    # 以下分组分别对应 config.toml 的 [app] / [paths] / [clean] / [alerts] /
    # [algorithm] / [pb_hgb] / [review] / [train] / [server]；
    # 工作面相关字段由 configs/faces/*.toml 提供，config.toml 未写出的全局字段取默认值。
    app: AppCfg = field(default_factory=AppCfg)
    face: FaceCfg = field(default_factory=FaceCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)
    clean: CleanCfg = field(default_factory=CleanCfg)
    alerts: AlertsCfg = field(default_factory=AlertsCfg)
    source: SourceCfg = field(default_factory=SourceCfg)
    algorithm: AlgorithmCfg = field(default_factory=AlgorithmCfg)
    lightgbm: LightGbmCfg = field(default_factory=LightGbmCfg)
    pinn: PinnCfg = field(default_factory=PinnCfg)
    pb_hgb: PbHgbCfg = field(default_factory=PbHgbCfg)
    review: ReviewCfg = field(default_factory=ReviewCfg)
    train: TrainCfg = field(default_factory=TrainCfg)
    recognizer_train: RecognizerTrainCfg = field(default_factory=RecognizerTrainCfg)
    server: ServerCfg = field(default_factory=ServerCfg)
    # 配置目录扫描得到的所有工作面
    faces: dict[str, FaceProfile] = field(default_factory=dict)
    # 当前工作面的识别内核配置（仅 OPC UA 面使用）
    recognizer: RecognizerCfg | None = None
    # 项目根目录；所有相对路径都以此为基准解析
    base_dir: Path = ROOT
    # 中心配置库路径；由 load_config 写入
    config_db: Path | None = None

    def path(self, rel: str) -> Path:
        """把相对路径解析为基于 base_dir 的绝对路径；已是绝对路径则原样返回。"""
        p = Path(rel)
        return p if p.is_absolute() else self.base_dir / p

    @property
    def var_dir(self) -> Path:
        """运行数据目录（本地库、模型、识别状态）。"""
        return self.path(self.paths.var_dir)

    @property
    def db_path(self) -> Path:
        """本地 SQLite 库路径：var/yyzj.db。"""
        return self.var_dir / "yyzj.db"

    @property
    def models_dir(self) -> Path:
        """模型版本目录：var/models/vNNNN/。"""
        return self.var_dir / "models"

    @property
    def workspaces_dir(self) -> Path:
        """每个工作面的独立工作区根目录。"""
        return self.path(self.paths.workspaces_dir)

    @property
    def face_ids(self) -> list[str]:
        return list(self.faces)

    def for_face(self, face_id: str) -> "Config":
        """返回某个工作面的独立 Config 副本；DB/模型/日志路径都指向该面工作区。"""
        profile = self.faces.get(face_id)
        if profile is None:
            raise KeyError(f"未知工作面：{face_id}")
        c = copy.deepcopy(self)
        c.face = copy.deepcopy(profile.face)
        c.source = copy.deepcopy(profile.source)
        c.recognizer = copy.deepcopy(profile.recognizer) if profile.recognizer else None
        if profile.algorithms is not None:
            for name in ("RF_LSTM", "LightGBM", "PB_HGB", "PINN"):
                setattr(c.algorithm, name, name in profile.algorithms)
        # 按面算法参数覆盖：全局默认值 < face_config
        for section in ("clean", "review", "train", "lightgbm", "pinn", "pb_hgb"):
            data = (profile.overrides or {}).get(section)
            if section == "review" and isinstance(data, dict):
                # 只允许现场噪声/制度类阈值下沉；阻塞类安全阈值保持全局。
                data = {key: value for key, value in data.items()
                        if key in FACE_REVIEW_KEYS}
            if isinstance(data, dict) and data:
                unknown = _fill(getattr(c, section), data, f"{face_id}:{section}.")
                if unknown:
                    print(f"警告：工作面 {face_id} 的按面配置包含未识别项 {', '.join(unknown)}，已忽略",
                          file=sys.stderr, flush=True)
        if int(c.face.n_supports) <= 0:
            raise ValueError(f"工作面 {face_id} 的 n_supports 未配置")
        if float(c.face.step_m) <= 0:
            raise ValueError(f"工作面 {face_id} 的 step_m 未配置")
        if c.face.face_length_m is None and c.face.support_spacing_m is not None:
            c.face.face_length_m = round(float(c.face.n_supports) * float(c.face.support_spacing_m), 3)
        c.paths.var_dir = str(self.workspaces_dir / face_id)
        return c


def _fill(obj, data: dict, prefix: str = "") -> list[str]:
    """把 dict 覆盖到 dataclass 实例上，返回未识别的键（带 section 前缀，由调用方告警）。

    配置里只保留现场需要改的项，其余走 dataclass 默认值；未知键必须报出来，
    否则手写 [train] 之类调参时打错一个键名会静默失效。
    """
    known = {f.name for f in fields(obj)}
    unknown = [f"{prefix}{k}" for k in data if k not in known]
    for f in fields(obj):
        if f.name not in data:
            continue
        cur = getattr(obj, f.name)
        if is_dataclass(cur):
            unknown += _fill(cur, data[f.name], f"{prefix}{f.name}.")
        else:
            setattr(obj, f.name, data[f.name])
    return unknown


def _profile_from_dict(data: dict, path: Path) -> tuple[FaceProfile, list[str]]:
    """解析一个 configs/faces/*.toml；返回 profile 与未识别键。"""
    face_fields = {f.name for f in fields(FaceCfg)}
    face = FaceCfg()
    unknown = _fill(face, {k: v for k, v in data.items() if k in face_fields}, f"{path.name}:")
    if not face.id:
        raise ValueError(f"{path}: 缺少工作面 id")
    if not FACE_ID_RE.match(str(face.id)):
        raise ValueError(f"{path}: 工作面 id 只能包含字母、数字、下划线、短横线，长度 1–64：{face.id}")
    if int(face.n_supports) <= 0:
        raise ValueError(f"{path}: n_supports 必须为正整数")
    if face.support_spacing_m is not None and float(face.support_spacing_m) <= 0:
        raise ValueError(f"{path}: support_spacing_m 必须大于 0")
    if face.face_length_m is not None and float(face.face_length_m) <= 0:
        raise ValueError(f"{path}: face_length_m 必须大于 0")
    if not face.name:
        face.name = face.id

    source = SourceCfg()
    source_data = data.get("source") or {}
    if not isinstance(source_data, dict):
        raise ValueError(f"{path}: [source] 必须是表")
    unknown += _fill(source, source_data, f"{path.name}:source.")
    source.type = str(source_data.get("type") or "opcua").lower()
    if source.type != "opcua":
        raise ValueError(f"{path}: 只支持 source.type = 'opcua'（现场 OPC UA 或 OPC mock）")
    if not source.url:
        raise ValueError(f"{path}: 必须配置 source.url")
    if int(source.index_end) < int(source.index_start):
        raise ValueError(f"{path}: source.index_end 不能小于 index_start")
    if int(source.index_step) < 1:
        raise ValueError(f"{path}: source.index_step 必须 >= 1")
    count = len(range(int(source.index_start), int(source.index_end) + 1, int(source.index_step)))
    if count != int(face.n_supports):
        raise ValueError(f"{path}: 支架范围 {source.index_start}..{source.index_end}（步长 {source.index_step}）"
                         f"实际 {count} 个，与 n_supports={face.n_supports} 不一致")
    if not source.points:
        raise ValueError(f"{path}: source.points 不能为空")
    if not source.tag or source.tag == "sim":
        source.tag = "opcua"

    recognizer = RecognizerCfg()
    recognizer_data = dict(data.get("recognizer") or {})
    # 旧配置里的模型路径已废弃；迁移时静默丢弃，不当作未识别字段告警。
    recognizer_data.pop("model", None)
    unknown += _fill(recognizer, recognizer_data, f"{path.name}:recognizer.")
    if not recognizer.state:
        raise ValueError(f"{path}: 必须配置 recognizer.state")
    if int(recognizer.decision_minutes) < 1 or 60 % int(recognizer.decision_minutes):
        raise ValueError(f"{path}: recognizer.decision_minutes 必须是能整除 60 的正整数")
    if int(recognizer.start_cut) < 1:
        raise ValueError(f"{path}: recognizer.start_cut 必须 >= 1")
    if float(recognizer.base_distance_m) < 0:
        raise ValueError(f"{path}: recognizer.base_distance_m 不能为负")

    algorithms = data.get("algorithms")
    if algorithms is not None:
        if not isinstance(algorithms, list):
            raise ValueError(f"{path}: algorithms 必须是数组")
        allowed = {"RF_LSTM", "LightGBM", "PINN", "PB_HGB"}
        bad = [a for a in algorithms if a not in allowed]
        if bad:
            raise ValueError(f"{path}: 未注册的算法 {bad}")
        algorithms = list(dict.fromkeys(algorithms))

    return FaceProfile(face=face, source=source, recognizer=recognizer, algorithms=algorithms), unknown


GLOBAL_SECTIONS = ("app", "paths", "clean", "alerts", "algorithm", "lightgbm",
                   "pinn", "pb_hgb", "review", "train", "recognizer_train", "server")

# 允许按工作面覆盖的审核参数：现场噪声/制度类。
# max_invalid_ratio / max_over_range / max_excluded_ratio / pending_block_alert
# 属于数据质量底线，保持全局，避免某个面悄悄放宽。
FACE_REVIEW_KEYS = {"jump_mpa", "stuck_cuts", "sample_rate",
                    "upgrade_excluded_ratio", "dev_mpa", "dev_supports"}

# 已移除的旧配置项：读取和设置页展示时静默丢弃，避免旧配置库反复告警。
REMOVED_GLOBAL_KEYS = {
    "train": {"worker_threads", "worker_memory_mb", "train_worker_priority"},
}


def default_global_sections() -> dict[str, dict]:
    """代码默认值；首次建库时写入 global_config。"""
    cfg = Config()
    return {name: asdict(getattr(cfg, name)) for name in GLOBAL_SECTIONS}


def load_config(config_db: str | os.PathLike | None = None,
                overrides: dict | None = None,
                require_faces: bool = False,
                store: ConfigStore | None = None) -> Config:
    """从中心配置库构造 Config；不读取 TOML。"""
    store = store or ConfigStore(config_db or default_config_db())
    store.ensure_global_defaults(default_global_sections())
    cfg = Config(base_dir=ROOT, config_db=store.path)
    unknown: list[str] = []
    for section, item in store.list_global().items():
        if hasattr(cfg, section) and is_dataclass(getattr(cfg, section)):
            data = dict(item["data"])
            for key in REMOVED_GLOBAL_KEYS.get(section, ()):
                data.pop(key, None)
            unknown += _fill(getattr(cfg, section), data, f"{section}.")
    if overrides:
        unknown += _fill(cfg, overrides)

    profiles: dict[str, FaceProfile] = {}
    for row in store.list_faces():
        try:
            profile, more_unknown = _profile_from_dict(row, Path(row["id"]))
        except Exception as exc:
            print(f"警告：配置库中的工作面 {row.get('id')} 无法加载：{exc}",
                  file=sys.stderr, flush=True)
            continue
        unknown += more_unknown
        if profile.recognizer is not None:
            profile.recognizer.state = normalize_state_path(
                profile.recognizer.state, profile.face.id, cfg.workspaces_dir, cfg.base_dir)
        profile.revision = int(row.get("revision") or 0)
        profile.onboarding = str(row.get("onboarding") or "draft")
        profile.onboarding_reason = str(row.get("onboarding_reason") or "")
        meta = row.get("history_meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except (TypeError, ValueError):
                meta = {}
        profile.history_meta = meta if isinstance(meta, dict) else {}
        try:
            profile.overrides = store.list_face_config(profile.face.id)
        except Exception:
            profile.overrides = {}
        profiles[profile.face.id] = profile

    cfg.faces = profiles
    if profiles:
        default_face = cfg.app.default_face or next(iter(profiles))
        if default_face not in profiles:
            default_face = next(iter(profiles))
        cfg.app.default_face = default_face
        d = profiles[default_face]
        cfg.face, cfg.source, cfg.recognizer = (
            copy.deepcopy(d.face), copy.deepcopy(d.source), copy.deepcopy(d.recognizer))
    else:
        cfg.app.default_face = ""
        cfg.face = FaceCfg()
        cfg.source = SourceCfg()
        cfg.recognizer = None

    cfg.app.opc_mode = str(cfg.app.opc_mode).lower()
    if cfg.app.opc_mode not in ("all", "active"):
        raise ValueError(f"[app].opc_mode 只能是 all 或 active：{cfg.app.opc_mode}")

    if require_faces and not profiles:
        raise RuntimeError("配置库中还没有工作面；请打开页面新建第一个工作面")

    if unknown:
        print(f"警告：配置库中有未识别的配置项 {', '.join(unknown)}，已忽略；"
              f"有效项及其默认值见 yyzj/config.py", file=sys.stderr, flush=True)
    # 让上层（serve/trainer/mock）共用同一个 store，避免重复打开。
    cfg.store = store  # type: ignore[attr-defined]
    return cfg
