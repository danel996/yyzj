/** 服务端 /api/v1 与 WebSocket 推送的数据结构（对应 yyzj/server）。 */

export type ReviewStatus = 'pending' | 'approved' | 'auto_approved' | 'rejected';
export type ModelStatus = 'active' | 'candidate' | 'archived' | 'rejected';
/** 审核模式：auto 已不再是运行模式，仅历史数据保留 auto_approved 状态 */
export type ReviewMode = 'hybrid' | 'manual';
export type AlertLevel = 0 | 1 | 2;
export type TrainMode = 'finetune' | 'full';

/** 一刀 172 个支架的读数，{@link null} 表示缺测 */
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
  values: CutValues;
  status?: ReviewStatus;
  source?: string;
  qc?: QcReport | null;
}

export interface Prediction {
  model_version: string | null;
  base_cut: number;
  target_cut: number;
  target_distance_m?: number;
  values: CutValues;
  /** 多算法：每个算法一条（顶层 values 仍取主算法，兼容旧代码） */
  series?: AlgorithmSeries[];
  /** 未产出曲线的算法 → 原因（如“缺 5 分钟数据（截止 …）”） */
  missing?: Record<string, string>;
  /** 主算法（rf_lstm）未产出时为 true；此时顶层 values 为空 */
  primary_missing?: boolean;
  created_at?: string;
}

/** 单个算法的一条预测曲线（下一刀 172 个支架；pb_hgb 带 80% 区间） */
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
  /** pb_hgb：5 分钟数据截止时刻与是否已覆盖最新一刀 */
  p5_last_ts?: string | null;
  p5_covers_until_cut?: boolean;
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
  auto_promote: boolean;
  train_every_n_cuts: number;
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
}

/** 未来某一刀的 rf_lstm 预测剖面（工作面压力分布预测模式） */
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
  /** 5 分钟数据截止时刻（pb_hgb 用），无数据为 null */
  p5_last_ts?: string | null;
  pending_count: number;
  /** 待审数是否已达到积压阈值（服务端 pending_block_alert） */
  pending_backlog?: boolean;
  pending_threshold?: number;
  source: string | null;
  settings: Settings;
  reading: HydraulicCut | null;
  prediction: Prediction | null;
  alerts: AlertItem[];
}

/** WebSocket 消息信封 */
export interface RealtimeMessage<T = unknown> {
  type: string;
  ts: string;
  data: T;
}
