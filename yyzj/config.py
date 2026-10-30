"""读取 config.toml。环境变量 YYZJ_CONFIG 可指定其他配置文件。

配置优先级（后者覆盖前者）：
    代码默认值（本文件各 dataclass） < config.toml 中的同名分组 < load_config(overrides=...)

只有本文件中存在的键才会被读取；config.toml 写错键名会在启动时打印“未识别的配置项”警告。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

import tomli

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class FaceCfg:
    """工作面基本信息。"""

    # 工作面标识，写入 cuts.face_id / model_versions.face_id；换工作面时必须修改
    id: str = "40109"
    # 液压支架数量；必须与对方宽表的支架列数一致，否则每刀都会被 shape 规则拦截
    n_supports: int = 172
    # 每刀推进距离（米），用于根据上一刀位置推算下一刀目标位置
    step_m: float = 0.865
    # 历史宽表（xlsx）路径；bootstrap 导入与仿真器统计拟合使用，相对路径基于 config.toml 所在目录
    history_xlsx: str = "datas/40109总推进距离矿压数据.xlsx"


@dataclass
class PathsCfg:
    """运行数据目录。"""

    # 本地库 yyzj.db、模型目录 models/ 与临时文件都放在这里；相对路径基于 config.toml 所在目录
    var_dir: str = "var"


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
    """对方数据库（现场库/仿真库）的连接参数与字段映射。"""

    # SQLAlchemy 连接串。sqlite:///相对路径按 config.toml 所在目录解析；
    # 其他数据库写完整的 SQLAlchemy URL，例如 mysql+pymysql://user:pass@host/db
    url: str = "sqlite:///var/sim_remote.db"
    # 对方宽表表名
    table: str = "pressure_cuts"
    # 刀号列名；必须是整数且单调递增，作为增量读取的水位线
    cut_col: str = "相对刀数"
    # 推进距离列名（米，浮点）
    distance_col: str = "推进距离"
    # 进刀时间列名，建议格式 YYYY-MM-DD HH:MM:SS
    time_col: str = "进刀时间"
    # 支架列模板；i 从 1 到 n_supports，例如 "{i}#" 展开为 "1#"、"2#"……
    support_col: str = "{i}#"
    # 服务进程轮询对方库的间隔（秒）
    poll_seconds: float = 2.0
    # 单次最多读取的刀数，避免一次拉取过多数据
    batch_limit: int = 50
    # 数据来源标记：sim=仿真数据，remote=现场数据；写入 cuts.source，用于区分/清理
    tag: str = "sim"


@dataclass
class Source5Cfg:
    """5 分钟双通道数据源（pb_hgb 用）的连接参数与字段映射。

    现状：p5 历史由 `p5-import` 从监测系统导出的 Excel 一次性导入；增量轮询默认关闭，
    现场开通后改 url/表名/列名并置 enabled=true 即可。
    """

    # 是否启用增量轮询；默认关闭，避免没有现场表时反复重连
    enabled: bool = False
    # SQLAlchemy 连接串；sqlite:///相对路径按 config.toml 所在目录解析
    url: str = "sqlite:///var/sim_remote_p5.db"
    # A 通道（“压力数据”）表名；一行一个时刻，列为 1#..N#
    table_a: str = "pressure_5min"
    # B 通道（“左后压力数据”）表名
    table_b: str = "left_pressure_5min"
    # 时刻列名；必须是 5 分钟网格上的时间
    time_col: str = "时刻"
    # 支架列模板；i 从 1 到 n_supports
    support_col: str = "{i}#"
    # 轮询间隔（秒）
    poll_seconds: float = 10.0
    # 单次最多读取的时刻数
    batch_limit: int = 500
    # 数据来源标记；写入 p5.source
    tag: str = "remote"
    # 现场导出的 5 分钟 Excel 目录（p5-import 与 bootstrap 使用），相对路径基于 config.toml 所在目录
    history_dir: str = "pb_hgb/shuju/40109"


@dataclass
class AlgorithmCfg:
    """算法启用开关（[algorithm]）。

    每个算法一个布尔开关，默认都启用；服务只加载启用集合内的算法，
    大屏的勾选列表也直接来自这里（禁用的算法不会出现）。
    """

    # 随机森林–长短期记忆网络堆叠集成回归模型
    rf_lstm: bool = True
    # 物理基线+HGB修正模型
    pb_hgb: bool = True

    def resolved(self) -> list[str]:
        """按固定顺序解析出启用的算法名（未去重、未校验注册表）。"""
        return [name for name in ("rf_lstm", "pb_hgb") if getattr(self, name, False)]


@dataclass
class HgbCfg:
    """物理基线+HGB 修正模型（pb_hgb）的参数。"""

    # 每刀停留时间（分钟）：物理基线把 Burgers 时效曲线外推到 tt + dwell_min
    dwell_min: float = 60.0
    # 移架预警概率阈值（5 分钟头使用；本期面板不展示）
    warn: float = 0.5
    # 开采初期前 start_m 米不参与统计
    start_m: float = 20.0
    # 截深（m）；必须与 [face].step_m 一致，不一致时启动即报错
    jie_m: float = 0.865
    # HGB 超参数（对照预训练权重 hgb_final.joblib）
    hgb_max_iter: int = 500
    hgb_learning_rate: float = 0.1
    hgb_max_leaf_nodes: int = 63
    hgb_min_samples_leaf: int = 200
    hgb_l2: float = 1.0
    # 保形区间常数；None 表示按验证段自动计算
    conformal_q: float | None = None
    # pb_hgb 交付包目录：训练时读取 params_5min.json 的 Burgers 系数与特征名；
    # 预训练权重不再作为运行时兜底（它是 5 分钟尺度，不能用于下一刀面板）
    pretrained_dir: str = "pb_hgb/models"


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
    # [source5] / [algorithm] / [hgb] / [simulator] / [review] / [train] / [server]；
    # config.toml 未写出的字段取这里各字段的默认值。
    face: FaceCfg = field(default_factory=FaceCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)
    clean: CleanCfg = field(default_factory=CleanCfg)
    alerts: AlertsCfg = field(default_factory=AlertsCfg)
    source: SourceCfg = field(default_factory=SourceCfg)
    source5: Source5Cfg = field(default_factory=Source5Cfg)
    algorithm: AlgorithmCfg = field(default_factory=AlgorithmCfg)
    hgb: HgbCfg = field(default_factory=HgbCfg)
    simulator: SimulatorCfg = field(default_factory=SimulatorCfg)
    review: ReviewCfg = field(default_factory=ReviewCfg)
    train: TrainCfg = field(default_factory=TrainCfg)
    server: ServerCfg = field(default_factory=ServerCfg)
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


def load_config(path: str | os.PathLike | None = None, overrides: dict | None = None) -> Config:
    """加载配置。

    path 为空时依次尝试环境变量 YYZJ_CONFIG、项目根目录 config.toml；
    文件不存在时全部使用代码默认值。overrides 用于测试或临时覆盖，优先级最高。
    返回的 Config.base_dir 始终是配置文件所在目录，相对路径据此解析。
    """
    path = Path(path or os.environ.get("YYZJ_CONFIG") or ROOT / "config.toml")
    cfg = Config(base_dir=path.resolve().parent)
    unknown: list[str] = []
    if path.exists():
        with open(path, "rb") as f:
            unknown += _fill(cfg, tomli.load(f))
    if overrides:
        unknown += _fill(cfg, overrides)
    if unknown:
        print(f"警告：{path.name} 中有未识别的配置项 {', '.join(unknown)}，已忽略；"
              f"有效项及其默认值见 yyzj/config.py", file=sys.stderr, flush=True)
    return cfg
