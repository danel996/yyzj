"""读取 config.toml。环境变量 YYZJ_CONFIG 可指定其他配置文件。

配置优先级（后者覆盖前者）：
    代码默认值（本文件各 dataclass） < config.toml 中的同名分组 < load_config(overrides=...)

只有本文件中存在的键才会被读取；config.toml 写错键名会在启动时打印“未识别的配置项”警告。
"""
from __future__ import annotations

import copy
import os
import re
import sys
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

import tomli

ROOT = Path(__file__).resolve().parent.parent
FACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class AppCfg:
    """多工作面运行参数。"""

    # 前端/API 未显式传 face 时使用的工作面 id
    default_face: str = ""
    # 工作面 profile 目录；相对路径基于 config.toml 所在目录
    faces_dir: str = "configs/faces"


@dataclass
class FaceCfg:
    """工作面基本信息。"""

    # 工作面标识，写入 cuts.face_id / model_versions.face_id；只用于 URL/WS/目录，不是支架数
    id: str = "40109"
    # 界面显示名称，可用中文
    name: str = ""
    # 液压支架数量；必须与宽表支架列数、识别模型训练时的支架数一致
    n_supports: int = 172
    # 每刀推进距离（米），用于根据上一刀位置推算下一刀目标位置
    step_m: float = 0.865
    # 历史宽表（xlsx）路径；bootstrap 导入使用，相对路径基于 config.toml 所在目录
    history_xlsx: str = "datas/40109总推进距离矿压数据.xlsx"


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
    """工作面数据源。

    type = "opcua"：主项目内置 OPC UA 采集，直接进入实时流水线；
    type = "xlsx"：轮询标准逐刀表（回放/过渡）；
    type = "sql"：仅旧单工作面配置兼容保留，新的 profile 不允许使用。
    """

    type: str = "sql"
    # ---- xlsx ----
    # 标准逐刀表路径/工作表；相对路径基于 config.toml 所在目录
    path: str = ""
    sheet: str = ""
    # ---- opcua ----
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
    # 仅 mock/测试：每轮给采集时间前进的秒数；0=使用真实当前时间
    time_step_seconds: float = 0.0
    # 每刀推进距离（米/刀）
    advance_per_cut_m: float = 1.0
    # ---- 通用 ----
    # xlsx/sql 轮询间隔（秒）
    poll_seconds: float = 2.0
    # SQL 单次最多读取刀数（仅旧兼容）
    batch_limit: int = 50
    # 数据来源标记：opcua / mock / real / sim；写入 cuts.source
    tag: str = "sim"
    # ---- 旧 SQL 兼容字段（新的 opcua/xlsx profile 不使用）----
    table: str = "pressure_cuts"
    cut_col: str = "相对刀数"
    distance_col: str = "推进距离"
    time_col: str = "进刀时间"
    support_col: str = "{i}#"


@dataclass
class RecognizerCfg:
    """OPC UA 切刀识别内核参数（从 Excel 版提取）。"""

    # 识别模型路径；相对 config.toml 所在目录
    model: str = ""
    # 识别状态文件；相对 config.toml 所在目录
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
class FaceProfile:
    """一个工作面的完整配置（来自 configs/faces/<id>.toml）。"""

    face: FaceCfg
    source: SourceCfg
    recognizer: RecognizerCfg | None = None
    algorithms: list[str] | None = None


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

    def resolved(self) -> list[str]:
        """按固定顺序解析出启用的算法名（未去重、未校验注册表）。"""
        return [name for name in ("RF_LSTM", "LightGBM", "PINN", "PB_HGB")
                if getattr(self, name, False)]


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
class SimulatorCfg:
    """仿真“对方数据库”的参数，仅验收/演示期使用。"""

    # 仿真库连接串；固定写 var/sim_remote.db，与 [source].url 解耦，避免误写现场库
    url: str = "sqlite:///var/sim_remote.db"
    # 每刀生成间隔（秒）
    interval_seconds: float = 10.0
    # 随机种子；相同种子可复现同一组仿真数据
    seed: int = 42
    # 场景：normal=正常来压，faulty=注入传感器异常/断线，用于演示审核流程
    scenario: str = "normal"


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
    # 训练器守护进程轮询“手动训练请求 / 自动触发条件”的间隔（秒）
    poll_seconds: float = 5.0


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

    # 以下分组分别对应 config.toml 的 [face] / [paths] / [clean] / [alerts] / [source] /
    # [algorithm] / [pb_hgb] / [simulator] / [review] / [train] / [server]；
    # config.toml 未写出的字段取这里各字段的默认值。
    app: AppCfg = field(default_factory=AppCfg)
    face: FaceCfg = field(default_factory=FaceCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)
    clean: CleanCfg = field(default_factory=CleanCfg)
    alerts: AlertsCfg = field(default_factory=AlertsCfg)
    source: SourceCfg = field(default_factory=SourceCfg)
    algorithm: AlgorithmCfg = field(default_factory=AlgorithmCfg)
    pb_hgb: PbHgbCfg = field(default_factory=PbHgbCfg)
    simulator: SimulatorCfg = field(default_factory=SimulatorCfg)
    review: ReviewCfg = field(default_factory=ReviewCfg)
    train: TrainCfg = field(default_factory=TrainCfg)
    server: ServerCfg = field(default_factory=ServerCfg)
    # 配置目录扫描得到的所有工作面；legacy 单面模式也会生成一条
    faces: dict[str, FaceProfile] = field(default_factory=dict)
    # 默认工作面的识别内核配置（仅 OPC UA 面使用）
    recognizer: RecognizerCfg | None = None
    # 没有 profile 目录时保持旧的 var/ 单面布局，避免旧部署数据“消失”
    legacy_single: bool = False
    # 配置文件所在目录；所有相对路径都以此为基准解析
    base_dir: Path = ROOT

    def path(self, rel: str) -> Path:
        """把相对路径解析为基于 base_dir 的绝对路径；已是绝对路径则原样返回。"""
        p = Path(rel)
        return p if p.is_absolute() else self.base_dir / p

    @property
    def var_dir(self) -> Path:
        """运行数据目录（本地库、模型、仿真库）。"""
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
    def profiles_dir(self) -> Path:
        """工作面 profile 目录。"""
        return self.path(self.app.faces_dir)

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
            for name in ("RF_LSTM", "LightGBM", "PINN", "PB_HGB"):
                setattr(c.algorithm, name, name in profile.algorithms)
        if not c.legacy_single:
            c.paths.var_dir = str(self.workspaces_dir / face_id)
        return c

    def sqlite_url(self, url: str) -> str:
        """把 sqlite:///相对路径 解析为基于 base_dir 的绝对路径。

        非 SQLite URL（mysql+pymysql://、mssql+pyodbc:// 等）原样返回，
        由 SQLAlchemy 交给对应的数据库驱动处理。
        """
        prefix = "sqlite:///"
        if url.startswith(prefix) and not Path(url[len(prefix):]).is_absolute():
            return prefix + str(self.base_dir / url[len(prefix):]).replace("\\", "/")
        return url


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
    if not face.name:
        face.name = face.id

    source = SourceCfg()
    source_data = data.get("source") or {}
    if not isinstance(source_data, dict):
        raise ValueError(f"{path}: [source] 必须是表")
    unknown += _fill(source, source_data, f"{path.name}:source.")
    if "type" not in source_data:
        if str(source.url).startswith("opc.tcp"):
            source.type = "opcua"
        elif source.path:
            source.type = "xlsx"
    source.type = str(source.type).lower()
    if source.type == "sql":
        raise ValueError(f"{path}: 新工作面 profile 不再支持 source.type = 'sql'，请用 opcua 或 xlsx")
    if source.type not in ("opcua", "xlsx"):
        raise ValueError(f"{path}: source.type 只能是 opcua 或 xlsx：{source.type}")

    if source.type == "opcua":
        if not source.url:
            raise ValueError(f"{path}: source.type=opcua 时必须配置 source.url")
        if int(source.index_end) < int(source.index_start):
            raise ValueError(f"{path}: source.index_end 不能小于 index_start")
        if int(source.index_end) - int(source.index_start) + 1 != int(face.n_supports):
            raise ValueError(f"{path}: 支架范围 {source.index_start}..{source.index_end} 与 n_supports={face.n_supports} 不一致")
        if not source.points:
            raise ValueError(f"{path}: source.points 不能为空")
        if not source.tag or source.tag == "sim":
            source.tag = "opcua"
    else:
        if not source.path:
            raise ValueError(f"{path}: source.type=xlsx 时必须配置 source.path")
        if not source.tag or source.tag == "sim":
            source.tag = "xlsx"

    recognizer = None
    if source.type == "opcua" or "recognizer" in data:
        recognizer = RecognizerCfg()
        unknown += _fill(recognizer, data.get("recognizer") or {}, f"{path.name}:recognizer.")
        if source.type == "opcua":
            if not recognizer.model:
                raise ValueError(f"{path}: source.type=opcua 时必须配置 recognizer.model")
            if not recognizer.state:
                raise ValueError(f"{path}: source.type=opcua 时必须配置 recognizer.state")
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


def load_config(path: str | os.PathLike | None = None, overrides: dict | None = None,
                faces_dir: str | os.PathLike | None = None) -> Config:
    """加载全局配置与工作面 profile。

    优先级：命令行 faces_dir > 环境变量 YYZJ_FACES_DIR > [app].faces_dir > configs/faces。
    没有 profile 时回退旧 [face]/[source] 单工作面模式。
    """
    path = Path(path or os.environ.get("YYZJ_CONFIG") or ROOT / "config.toml")
    cfg = Config(base_dir=path.resolve().parent)
    unknown: list[str] = []
    if path.exists():
        with open(path, "rb") as f:
            unknown += _fill(cfg, tomli.load(f))
    if overrides:
        unknown += _fill(cfg, overrides)

    explicit_dir = faces_dir or os.environ.get("YYZJ_FACES_DIR")
    if explicit_dir:
        profiles_dir = Path(explicit_dir)
        if not profiles_dir.is_absolute():
            profiles_dir = Path.cwd() / profiles_dir
    else:
        profiles_dir = cfg.path(cfg.app.faces_dir)

    profiles: dict[str, FaceProfile] = {}
    if profiles_dir.is_dir():
        cfg.app.faces_dir = str(profiles_dir)
        for profile_path in sorted(profiles_dir.glob("*.toml")):
            try:
                with open(profile_path, "rb") as f:
                    data = tomli.load(f)
            except Exception as e:
                raise ValueError(f"读取工作面 profile 失败 {profile_path}: {e}") from e
            profile, more_unknown = _profile_from_dict(data, profile_path)
            unknown += more_unknown
            if profile.face.id in profiles:
                raise ValueError(f"重复的工作面 id={profile.face.id}：{profile_path}")
            profiles[profile.face.id] = profile
    elif faces_dir:
        raise FileNotFoundError(f"工作面 profile 目录不存在：{profiles_dir}")

    if profiles:
        default_face = cfg.app.default_face or next(iter(profiles))
        if default_face not in profiles:
            raise ValueError(f"[app].default_face={default_face} 不在工作面 profile 中：{', '.join(profiles)}")
        cfg.faces = profiles
        cfg.app.default_face = default_face
        d = profiles[default_face]
        cfg.face, cfg.source, cfg.recognizer = (
            copy.deepcopy(d.face), copy.deepcopy(d.source), copy.deepcopy(d.recognizer))
    else:
        legacy_id = cfg.face.id
        cfg.legacy_single = True
        cfg.faces = {legacy_id: FaceProfile(copy.deepcopy(cfg.face), copy.deepcopy(cfg.source), None, None)}
        cfg.app.default_face = legacy_id
        cfg.recognizer = None

    if unknown:
        print(f"警告：{path.name} 中有未识别的配置项 {', '.join(unknown)}，已忽略；"
              f"有效项及其默认值见 yyzj/config.py", file=sys.stderr, flush=True)
    return cfg
