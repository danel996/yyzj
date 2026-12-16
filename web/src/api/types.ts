/** 服务端 /api/v1 与 WebSocket 推送的数据结构（对应 yyzj/server）。 */

export type ReviewStatus = 'pending' | 'approved' | 'auto_approved' | 'rejected';
export type ModelStatus = 'active' | 'candidate' | 'archived' | 'rejected';
/** 审核模式：auto 已不再是运行模式，仅历史数据保留 auto_approved 状态 */
export type ReviewMode = 'hybrid' | 'manual';
export type AlertLevel = 0 | 1 | 2;
export type TrainMode = 'finetune' | 'full';

/** 一刀全部支架的读数（支架数由面配置决定），{@link null} 表示缺测 */
export type CutValues = (number | null)[];

export interface QcIssue {
  rule: string;
  msg: string;
}

export interface QcReport {
  ok?: boolean;
  issues?: QcIssue[];
  bad_supports?: number[];
  /** 待审原因：manual / 拦截规则 / excluded_ratio / sampled / regression / deviation */
  review_reason?: string | null;
  /** 只读：同一刀在各算法有效口径下的有效/无效支架明细 */
  algorithm_validity?: Record<string, {
    algorithm: string;
    total: number;
    valid: number;
    invalid: number[];
    min: number;
    min_inclusive: boolean;
    max: number | null;
    max_inclusive: boolean;
  }>;
}

export interface CutSummary {
  cut_no: number;
  distance_m: number;
  cut_time: string | null;
  status: ReviewStatus;
  source: string;
  reviewer: string | null;
  reviewed_at: string | null;
  reason: string | null;
  excluded: number[];
  /** 数据检查命中的规则名 */
  issues: string[];
  /** 结构化数据检查结果：规则、命中支架数、支架号 */
  issues_detail?: { rule: string; count: number; supports: number[] }[];
  /** 数据检查判定的异常支架号（从 1 开始） */
  bad_supports: number[];
  /** 进入待处理的系统原因：manual / 拦截规则 / excluded_ratio / sampled / regression / deviation */
  review_reason?: string | null;
  values?: CutValues;
}

export interface CutDetail extends CutSummary {
  values: CutValues;
  qc: QcReport | null;
  prev_values: CutValues | null;
  predicted_values: CutValues | null;
  /** 按算法的预测值（键为算法名），历史抽屉据此展开预测列 */
  predicted_algorithms?: Record<string, CutValues | null> | null;
}

/** 服务端推送的实时一刀（reading / snapshot.reading） */
export interface HydraulicCut {
  cut_no: number;
  distance_m: number;
  cut_time?: string | null;
  /** OPC 源时间（仅实时 reading 消息带，入库快照可能没有） */
  source_time?: string | null;
  values: CutValues;
  status?: ReviewStatus;
  source?: string;
  qc?: QcReport | null;
}

/** OPC 采集周期内的实时轮廓（WS live / snapshot.live）：不是已落库的一刀 */
export interface LiveReading {
  values: CutValues;
  /** 采集时间（服务端/OPC 墙上时间） */
  at?: string | null;
  /** 当前刀号 K（识别内核 next_cut_no − 1）：最近识别出的那一刀，
   *  不是“正在采集的下一刀”；标定后由后端立即重推为新刀号 */
  cut_no?: number | null;
  /** 当前刀 K 的推进距离（next_distance_m − 一步） */
  distance_m?: number | null;
}

export interface Prediction {
  model_version: string | null;
  /** 基准刀 M（库内末刀）：预测仍用它推理 */
  base_cut: number;
  /** 目标刀 = 当前刀 K + 1（标定后取标定的下一刀） */
  target_cut: number;
  /** 缺口刀数 = target − base − 1：标定跳号时 base 与 target 之间没有实测的刀数；没有缺口为 0 */
  gap_cuts?: number;
  target_distance_m?: number;
  values: CutValues;
  /** 多算法：每个算法一条（顶层 values 仍取主算法，兼容旧代码） */
  series?: AlgorithmSeries[];
  /** 未产出曲线的算法 → 原因 */
  missing?: Record<string, string>;
  /** 主算法（RF_LSTM）未产出时为 true；此时顶层 values 为空 */
  primary_missing?: boolean;
  created_at?: string;
}

/** 单个算法的一条预测曲线（下一刀全部支架） */
export interface AlgorithmSeries {
  algorithm: string;
  title: string;
  version: string;
  values: CutValues;
  lo?: CutValues | null;
  hi?: CutValues | null;
}

/** 算法状态（/status.algorithms、WS algorithms_updated） */
export interface AlgorithmStatus {
  algorithm?: string;
  title: string;
  version: string | null;
  enabled: boolean;
  mode?: string | null;
  metrics?: ModelMetrics | Record<string, number> | null;
  train_to_cut?: number | null;
  age_hours?: number | null;
  behind_cuts?: number | null;
  /** 未加载的原因（无版本 / 加载失败） */
  reason?: string | null;
}

export interface ModelMetrics {
  holdout_mae?: number | null;
  holdout_rmse?: number | null;
  holdout_p10?: number | null;
  holdout_p20?: number | null;
  baseline_mae?: number | null;
  champion_mae?: number | null;
}

export interface ModelInfo {
  version: string;
  mode?: TrainMode | string | null;
  metrics?: ModelMetrics | null;
  train_to_cut?: number | null;
  includes_sim?: boolean;
  /** 模型创建/训练时间（ISO 字符串） */
  created_at?: string | null;
  /** 距上次训练的小时数 */
  age_hours?: number | null;
  /** 最新刀号 - 模型训练截止刀号 */
  behind_cuts?: number | null;
}

export interface ModelVersion {
  version: string;
  /** 版本所属算法；四个算法各自有版本与在线冠军 */
  algorithm: string;
  status: ModelStatus;
  mode: TrainMode | string;
  created_at: string;
  activated_at?: string | null;
  train_from_cut: number;
  train_to_cut: number;
  includes_sim: boolean;
  metrics: ModelMetrics;
  note?: string | null;
}

export interface ModelList {
  algorithm?: string | null;
  active: string | null;
  items: ModelVersion[];
}

export interface LiveMae {
  mae: number | null;
  baseline_mae: number | null;
  n: number;
}

export interface Settings {
  review_mode: ReviewMode;
  train_every_n_cuts: number;
  /** 挑战者 MAE 相对当前冠军的上限：1 + 该值（0.20 = UI 120%） */
  promote_tolerance?: number;
  /** 挑战者 MAE 相对“沿用上一刀”基线的上限：1 - 该值（-0.10 = UI 110%） */
  baseline_margin?: number;
  warn_mpa: number;
  danger_mpa: number;
  /** 面板勾选的算法集合（全局共享，写入 settings 表） */
  algorithms?: string[];
}

export interface AlertItem {
  time: string;
  level: AlertLevel;
  source?: string;
  msg: string;
}

export interface TrainRequest {
  id: number;
  mode: TrainMode | string;
  status: string;
  requested_by?: string | null;
  requested_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  message?: string | null;
}

export interface ReviewList {
  pending_count: number;
  items: CutSummary[];
}

/** 单个支架的历史实测压力点 */
export interface HistorySupportPoint {
  cut_no: number;
  distance_m: number;
  cut_time: string | null;
  value: number | null;
}

export interface HistorySupport {
  support: number;
  items: HistorySupportPoint[];
}

/** 围岩压力 3D 曲面的单刀数据 */
export interface SurfaceCut {
  cut_no: number;
  distance_m: number;
  cut_time: string | null;
  values: CutValues;
  predicted: CutValues | null;
  /** 审核状态（approved/auto_approved/pending）：pending 的刀悬停提示“待处理”；被驳回的不返回 */
  status?: string;
}

/** 未来某一刀的 RF_LSTM 预测剖面（工作面压力分布预测模式） */
export interface SurfaceForecastCut {
  horizon: number;
  cut_no: number;
  distance_m: number;
  values: CutValues;
}

/** 未来多刀预测：只含 horizon（10/20/30），不覆盖已推进距离 */
export interface SurfaceForecast {
  algorithm: string;
  title?: string;
  version?: string;
  base_cut?: number;
  base_distance_m?: number | null;
  /** 刀号标定跳过的刀数；0 或缺失表示连续推进，不显示缺口 */
  gap_cuts?: number;
  items: SurfaceForecastCut[];
  /** 无法产出预测时的原因（无模型 / 预测失败） */
  reason?: string;
}

export interface SurfaceData {
  n_supports: number;
  items: SurfaceCut[];
  forecast?: SurfaceForecast | null;
}

export interface Snapshot {
  face_id: string;
  n_supports: number;
  latest_cut: { cut_no: number; distance_m: number; cut_time: string | null; status: ReviewStatus; source: string } | null;
  model: ModelInfo | null;
  /** 每个启用算法的版本与陈旧度（仅 /status 与 snapshot 带） */
  algorithms?: Record<string, AlgorithmStatus>;
  live_mae: LiveMae;
  pending_count: number;
  /** 待审数是否已达到积压阈值（服务端 pending_block_alert） */
  pending_backlog?: boolean;
  pending_threshold?: number;
  source: string | null;
  settings: Settings;
  reading: HydraulicCut | null;
  prediction: Prediction | null;
  /** 当前采集周期的实时轮廓；旧服务端没有该字段 */
  live?: LiveReading | null;
  alerts: AlertItem[];
  /** 快照构建前的最后一条消息序号；前端据此忽略重复/滞后的增量消息 */
  last_seq?: number;
}

/** 工作面列表项 */
export type FaceTrainingState =
  | 'no_history'
  | 'unloaded'
  | 'not_started'
  | 'running'
  | 'failed'
  | 'cancelled'
  | 'partial'
  | 'done';

/** 首页部署流程“训练模型”步骤的状态；由 /faces 返回，前端不要自行拼接。 */
export interface FaceTraining {
  state: FaceTrainingState;
  job_id: number | null;
  job_status: string | null;
  progress: number;
  message: string | null;
  ready: number;
  total: number;
  missing: string[];
  retryable: boolean;
}

/** OPC UA 连接概况（/opc/status） */
export interface OpcStatus {
  face_id: string;
  name: string;
  connected: boolean;
  task_running: boolean;
  url: string;
  host: string;
  port: number | null;
  source_type: string;
  tag: string;
  refresh_seconds: number;
  device_type: string;
  device_count: number;
  points: string[];
  point_count: number;
  tag_count: number;
  last_read_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
  /** 识别器判刀异常（插件代码/模型问题），与 OPC 连接错误分开显示 */
  recognizer_error: { message: string; at: string | null } | null;
  paused_at: string | null;
  maintenance: {
    enabled: boolean;
    start_hour: number;
    end_hour: number;
    in_window: boolean;
    paused: boolean;
    manual_resume: boolean;
    override_until: string | null;
    next_start: string | null;
    next_resume: string | null;
  };
  clock: {
    local: string;
    opc: string | null;
    offset_seconds: number | null;
    source: 'opc' | 'cached' | 'local';
    synced_at: string | null;
    stale: boolean;
    error: string | null;
    warning: string | null;
  };
  /** mock 演示面的节奏与进度核对；非演示面为 null */
  demo?: OpcDemoStatus | null;
}

export interface OpcDemoStatus {
  cut_seconds: number;
  refresh_seconds: number;
  interval_seconds: number;
  time_step_seconds: number;
  clock_start: string | null;
  /** 最近一次核对时 mock 回放的原表刀号 */
  mock_cut: number | null;
  /** mock 状态：waiting / running / finished / out_of_range；读不到为 null */
  mock_state?: string | null;
  /** mock 进度与面刀号不一致时的提示；一致时为 null */
  mismatch: string | null;
}

/** POST /opc/demo/start 返回：给 mock 发出的开始指令与 mock 回报的状态 */
export interface DemoStartResult {
  face: string;
  start_cut: number;
  hold_seconds: number;
  mock_state: string | null;
  mock_state_label: string | null;
}

/** POST /opc/demo/reset 返回：回滚基线、删除数量、备份与 OPC 重启结果 */
export interface DemoResetResult {
  face: string;
  history_max_cut: number;
  start_cut: number;
  next_distance_m: number;
  deleted: Record<string, number>;
  mock_state: string | null;
  mock_state_label: string | null;
  backup: string;
  state_backup: string | null;
  opc: {
    restarted: boolean;
    connected: boolean | null;
    startup_ok: boolean | null;
    error: string | null;
  };
}

/** /opc/test 单个点位样本 */
export interface OpcTestSample {
  support: number;
  point: string;
  node_id: string;
  value: unknown;
  data_type?: string | null;
  status?: string | null;
  source_timestamp?: string | null;
  server_timestamp?: string | null;
  error?: string | null;
}

/** /opc/test 结果 */
export interface OpcTestResult {
  ok: boolean;
  connected: boolean;
  error?: string;
  url?: string;
  namespace_index?: number;
  namespaces?: Array<{ index: number; uri: string }>;
  rows?: number;
  tested_support?: number;
  tested_supports?: number[];
  sample?: Record<string, unknown> | null;
  samples?: OpcTestSample[];
  warnings: string[];
}

/** 工作面 profile 数据源 */
export interface ProfileSource {
  type: string;
  url: string;
  namespace_index: number;
  timeout_seconds: number;
  node_id_mode: string;
  node_id_template: string;
  index_start: number;
  index_end: number;
  index_step: number;
  points: string[];
  point_ids: Record<string, string>;
  refresh_seconds: number;
  /** 原始分钟证据（opc_minutes）保留天数 */
  minutes_keep_days: number;
  time_step_seconds: number;
  /** 仅 mock 演示面：演示出刀间隔（秒）；0 = 非演示面。设置后采集周期由后端按 ÷6 推算 */
  demo_cut_seconds?: number;
  /** 仅 mock 演示面：业务时间里的刀间隔（秒）；0 = 取历史刀间隔中位数 */
  demo_interval_seconds?: number;
  tag: string;
  /** 是否启用该面的 OPC 采集任务 */
  enabled: boolean;
  /** OPC 安全策略；None 表示不加密 */
  security_policy: string;
  username: string;
  /** 密码不回显；留空表示沿用原密码 */
  password: string;
  /** 只读：服务端是否已保存密码 */
  password_configured?: boolean;
  /** 是否已完成首页“配置 OPC”步骤 */
  configured: boolean;
}

/** 工作面 profile 识别参数 */
export interface ProfileRecognizer {
  /** 识别器 ID（recognizers/ 下的目录名）；旧配置缺省按默认识别器 */
  id?: string;
  state: string;
  decision_minutes: number;
  start_cut: number;
  base_distance_m: number;
  maintenance_start_hour: number;
  maintenance_end_hour: number;
  pressure_min: number;
  pressure_max: number;
  fill_value: number;
  threshold: number | null;
  min_gap_bins: number | null;
  valid_ratio_min: number | null;
}

/** 可选识别器（扫描 recognizers/ 得到） */
export interface RecognizerOption {
  id: string;
  title: string;
  description: string;
  has_model: boolean;
  trainable: boolean;
}

export interface RecognizerList {
  default: string;
  items: RecognizerOption[];
  /** 加载失败而被跳过的识别器目录 → 原因 */
  errors: Record<string, string>;
}

/** 识别器与识别模型当前生效信息（内置模型或面训练版本；无模型的识别器 source 为 none） */
export interface RecognizerInfo {
  recognizer?: string;
  title?: string;
  trainable?: boolean;
  source: 'builtin' | 'face' | 'none' | 'missing' | string;
  version: string | null;
  path: string;
  face: string;
  n_supports: number | null;
  trained_period: string | null;
  warning: string;
  ready: boolean;
}

export interface RecognizerReplayCounts {
  confirmed: number;
  predicted: number;
  matched: number;
  missed: number;
  extra: number;
  recall: number | null;
  precision: number | null;
}

/** /faces/{id}/recognizer */
export interface RecognizerStatus {
  face: string;
  current: RecognizerInfo;
  /** false：识别器无需训练（如逐刀快照），界面禁用训练入口 */
  trainable?: boolean;
  message?: string;
  progress: {
    confirmed_cuts: number;
    min_cuts: number;
    warn_below_cuts: number;
    days: number;
    min_days: number;
    ready: boolean;
    missing_cuts: number;
    missing_days: number;
    small_sample: boolean;
  } | null;
  versions: Array<{
    version: string;
    ready: boolean;
    status: string;
    created_at: string | null;
    trained_period: string | null;
    samples: Record<string, unknown>;
    replay: Record<string, unknown>;
    active: boolean;
  }>;
  keep_versions: number;
  job?: Job | null;
}

/** 可编辑的完整工作面配置 */
export interface FacePayload {
  id: string;
  name: string;
  n_supports: number;
  step_m: number;
  support_spacing_m: number | null;
  face_length_m: number | null;
  history_xlsx: string;
  history_meta?: Record<string, unknown> | null;
  algorithms: string[];
  source: ProfileSource;
  recognizer: ProfileRecognizer;
  revision?: number | null;
  onboarding?: string;
  onboarding_reason?: string;
}

/** /faces 列表项 */
export interface FaceSummary {
  id: string;
  name: string;
  n_supports: number;
  step_m: number;
  support_spacing_m?: number | null;
  face_length_m?: number | null;
  url: string;
  tag: string;
  algorithms: string[];
  revision: number;
  loaded: boolean;
  onboarding?: string;
  ready?: boolean;
  missing_algorithms?: string[];
  reason?: string;
  running: boolean;
  connected: boolean;
  maintenance_paused: boolean;
  /** mock 演示状态；非演示面或采集任务未启动时为 null */
  demo?: OpcDemoStatus | null;
  model_ready: boolean;
  /** 识别模型当前生效信息（内置 40108 或面训练版本） */
  recognizer?: RecognizerInfo;
  prediction_ready: Record<string, boolean>;
  /** 部署流程“训练模型”步骤的状态；旧接口没有时前端按 prediction_ready 兜底 */
  training?: FaceTraining | null;
  history_cuts: number | null;
  /** 历史是否已入库（库里有刀） */
  history_imported: boolean;
  /** 是否已完成首页“配置 OPC”步骤 */
  source_configured: boolean;
  /** 待处理（status=pending）刀数；服务端未提供时为 null */
  pending_count?: number | null;
  /** 近 20 刀立柱峰值压力（MPa，按刀号升序） */
  spark?: number[] | null;
  /** 与 spark 对齐的预测峰值；某刀没有预测时为 null */
  spark_pred?: (number | null)[] | null;
  /** spark 最后一刀对应的刀号 */
  spark_cut?: number | null;
  last_read_at: string | null;
  /** 本机与 OPC 的时钟偏差（秒）；未同步时为 null */
  clock_offset_seconds?: number | null;
  last_error: string | null;
  restart_required: boolean;
  default: boolean;
  created_at?: string | null;
  updated_at?: string | null;
}

/** /faces/{id} */
export interface FaceDetail {
  profile: FacePayload;
  file: string | null;
  revision: number;
  mtime: string | null;
  loaded: boolean;
  onboarding?: string;
  onboarding_reason?: string;
  ready?: boolean;
  missing_algorithms?: string[];
  recognizer?: RecognizerInfo;
  running: boolean;
  runtime: {
    face_id: string;
    db_max_cut: number;
    state: { path: string | null; exists: boolean; events?: number; last_minute?: string | null; error?: string };
  } | null;
  restart_required: string[];
  warnings: string[];
  unknown_keys: string[];
}

/** /faces/validate */
export interface FaceValidation {
  ok: boolean;
  errors: { field: string; message: string }[];
  warnings: { field: string; message: string }[];
  normalized: FacePayload | null;
  impact: {
    display: string[];
    hot: string[];
    restart_required: string[];
    blocked: string[];
  };
  unknown_keys?: string[];
}

/** 工作面保存结果 */
export interface FaceSaveResult {
  saved: boolean;
  id?: string;
  file: string | null;
  backup?: string | null;
  revision: number;
  applied: {
    opc_restarted: boolean;
    connected: boolean | null;
    fields: string[];
    reason?: string;
    error: string | null;
    rolled_back: boolean;
  };
  restart_required: string[];
  warnings?: { field: string; message: string }[];
}

export interface Job {
  id: number;
  kind: 'bootstrap' | 'train' | 'recognizer';
  face_id: string;
  algorithm: string | null;
  mode: string | null;
  force: boolean;
  params: Record<string, unknown>;
  status: 'queued' | 'running' | 'cancelling' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted';
  progress: number;
  message: string | null;
  log_path: string | null;
  boot_id: string | null;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  log_tail?: string;
}

export interface ProcessStatus {
  kind: 'trainer';
  face_id: string;
  pid: number | null;
  status: string;
  message: string | null;
  log_path: string | null;
  started_at: string | null;
  heartbeat_at: string | null;
}

export interface SystemConfig {
  sections: Record<string, { data: Record<string, unknown>; revision: number; updated_at: string }>;
  digest: string;
  boot_digest: string;
  restart_required: boolean;
}

/** /healthz */
export interface HealthStatus {
  ok: boolean;
  boot_id: string;
  model_loaded?: boolean;
  faces?: string[];
  restart_required?: boolean;
  pid?: number;
  data_dir?: string;
  data_writable?: boolean;
  data_free_gb?: number | null;
}

/** xlsx 解析结果 */
export interface HistoryIssue {
  level: 'error' | 'warning';
  code: string;
  field: string;
  message: string;
  supports?: number[];
}

export interface XlsxSummary {
  file: string;
  filename: string;
  relative_path: string;
  sheet: string;
  header_row: number;
  format?: 'wide' | 'long';
  n_supports: number;
  cuts: number;
  first_cut: number;
  last_cut: number;
  last_distance_m: number;
  support_spacing_m?: number | null;
  step_m?: number | null;
  face_length_m?: number | null;
  missing_ratio?: number;
  invalid_ratio?: number;
  distance_monotonic?: boolean;
  duplicate_distances?: number;
  approved_cut_count?: number;
  issues?: HistoryIssue[];
  suggested: {
    n_supports: number;
    step_m: number | null;
    support_spacing_m?: number | null;
    start_cut: number;
    base_distance_m: number;
  };
  warnings: string[];
}

/** /faces/{id}/config 的单段配置 */
export interface FaceConfigSection {
  data: Record<string, unknown>;
  revision: number;
  updated_at: string;
}

export interface FaceConfigResponse {
  face_id: string;
  sections: Record<string, FaceConfigSection>;
  effective: Record<string, Record<string, unknown>>;
}

/** WebSocket 消息信封 */
export interface RealtimeMessage<T = unknown> {
  type: string;
  ts: string;
  data: T;
  /** per-face 单调序号；ping 等全局消息没有该字段 */
  seq?: number;
}

/** 刀号标定：GET /faces/{id}/anchor */
/** 刀号标定对话框：系统已处理到第 K 刀、预测第 K+1 刀；标定值必须大于系统里已有的末刀 M */
export interface CutAnchorInfo {
  face: string;
  last_cut: { cut_no: number; cut_time: string | null } | null;
  max_cut: number;
  current_cut: number;
  next_cut_no: number;
  /** = 库内末刀 + 1 */
  min_anchor_cut: number;
  applied_live: boolean;
}

export interface AnchorApplyResult {
  face: string;
  anchor_cut: number;
  next_cut_no: number;
  next_distance_m: number;
  applied_live: boolean;
}

export interface OpcMinuteRow {
  minute: string;
  left: Array<number | null>;
  right: Array<number | null>;
}

export interface OpcMinutesBackfillResult {
  face: string;
  imported: number;
  first: string;
  last: string;
}

/** /opc/fingerprint：原始分钟证据的冻结体检（只回指纹，不回 221 路数组） */
export interface OpcFingerprint {
  face: string;
  rows: number;
  distinct: number;
  first: string | null;
  last: string | null;
  unchanged_minutes: number;
  frozen: boolean;
}

/** /opc/heatmap 上的一刀：bin 是所在时间片下标 */
export interface HeatmapCut {
  cut_no: number;
  cut_time: string | null;
  distance_m: number | null;
  bin: number;
}

/** /opc/heatmap 上的标定跳号：第 from_cut 刀之后标定为第 to_cut 刀 */
export interface HeatmapAnchor {
  at: string;
  from_cut: number;
  to_cut: number;
  bin: number;
}

/** /opc/heatmap：刀号标定辅助热力图（时间 × 支架号，格子取时间片内最小压力） */
export interface OpcHeatmap {
  face: string;
  side: 'left' | 'right';
  bin_minutes: number;
  start: string;
  end: string;
  n_supports: number;
  /** 每个时间片的起点 */
  times: string[];
  /** values[时间片][支架号 - 1]，无数据为 null */
  values: Array<Array<number | null>>;
  minute_count: number;
  /** 有数据的分钟占窗口的比例 */
  coverage: number;
  /** 低于该值（MPa）视为移架/未初撑；整片都低于它判为停机/无有效读数 */
  low_mpa?: number;
  /** 停机/无有效读数的时间片下标：整片压力都低于 low_mpa（现场停机、网关给 0 等） */
  stalled?: number[];
  /** 整片一个读数都没有的时间片区间（未采集），仓库里给的是全量，前端按可见范围裁剪 */
  interruptions?: Array<{ from: number; to: number }>;
  cuts: HeatmapCut[];
  anchors: HeatmapAnchor[];
  /** 导入的时间＋累计刀数锚点；无逐刀压力时也保留标记。 */
  corrections?: Array<CutCorrectionAnchor & { bin: number }>;
  /** 完整校正区间；范围内旧识别线由人工校正线替换。 */
  correction_range?: { start: string; end: string } | null;
}
export interface CutCorrectionAnchor { time: string; count: number }
export interface CutCorrectionPreview {
  anchors: CutCorrectionAnchor[];
  token: string;
  changes: Array<{ time: string; old_cut: number; new_cut: number; distance_m: number }>;
  changed: number;
  errors: string[];
  can_apply: boolean;
  next_cut_no: number;
  next_distance_m: number;
  backup?: string;
  state_backup?: string | null;
}

