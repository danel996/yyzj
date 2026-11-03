import type { AlertLevel, ModelStatus, ReviewMode, ReviewStatus, TrainMode } from '@/api/types';

/** 单刀审核状态（审核表专用） */
export const CUT_STATUS_TEXT: Record<ReviewStatus, string> = {
  pending: '待处理',
  approved: '已确认',
  auto_approved: '自动放行',
  rejected: '已作废'
};

/** 模型版本状态（模型表专用；rejected 表示未上线，不是“作废数据”） */
export const MODEL_STATUS_TEXT: Record<ModelStatus, string> = {
  active: '在线',
  candidate: '待上线',
  archived: '历史',
  rejected: '未上线'
};

/** 数据检查规则（qc.issues[].rule）的界面文案 */
export const ISSUE_TEXT: Record<string, string> = {
  invalid: '支架无读数',
  over_range: '压力读数超范围',
  order: '进刀记录错乱',
  shape: '支架数不符',
  excluded: '失效支架过多',
  jump: '压力突跳',
  stuck: '读数卡死'
};

/** Element Plus 标签配色：审核状态 */
export const REVIEW_TAG: Record<ReviewStatus, 'warning' | 'success' | 'danger' | 'info'> = {
  pending: 'warning',
  approved: 'success',
  auto_approved: 'success',
  rejected: 'danger'
};

/** Element Plus 标签配色：模型状态 */
export const MODEL_TAG: Record<ModelStatus, 'success' | 'warning' | 'info' | 'danger'> = {
  active: 'success',
  candidate: 'warning',
  archived: 'info',
  rejected: 'danger'
};

/** 审核模式只保留 hybrid / manual；auto 不再是运行模式 */
export const REVIEW_MODE_TEXT: Record<ReviewMode, string> = {
  hybrid: '自动放行正常数据（异常时人工确认）',
  manual: '全部人工确认'
};

/** 待处理原因（qc.review_reason） */
export const REVIEW_REASON_TEXT: Record<string, string> = {
  invalid: '数据异常',
  over_range: '数据异常',
  order: '数据异常',
  shape: '数据异常',
  excluded: '数据异常',
  blocked: '数据异常',
  manual: '人工复核（全部）',
  excluded_ratio: '失效支架过多',
  sampled: '定期抽检',
  regression: '模型误差偏高',
  deviation: '预测与实际不符'
};

/** Element Plus 标签配色：待处理原因 */
export const REVIEW_REASON_TAG: Record<string, 'primary' | 'success' | 'warning' | 'info' | 'danger'> = {
  invalid: 'danger',
  over_range: 'danger',
  order: 'danger',
  shape: 'danger',
  excluded: 'danger',
  blocked: 'danger',
  sampled: 'primary',
  manual: 'info',
  excluded_ratio: 'warning',
  regression: 'warning',
  deviation: 'warning'
};

export const TRAIN_MODE_TEXT: Record<TrainMode, string> = {
  finetune: '增量训练',
  full: '全量训练'
};

/** 顶栏与告警列表的等级样式 */
export const LEVEL_CLASS: Record<AlertLevel, string> = {
  0: 'level-0',
  1: 'level-1',
  2: 'level-2'
};

/** 液压支架：有效压力区间（低于下限视为移架/未初撑，高于上限视为异常） */
export const HYDRAULIC = {
  minValid: 5,
  maxValid: 60
};

/** 算法显示名 */
export const ALGORITHM_TEXT: Record<string, string> = {
  RF_LSTM: '随机森林–长短期记忆网络堆叠集成回归模型',
  LightGBM: '轻量级梯度提升树',
  PINN: '物理信息神经网络',
  PB_HGB: '物理基线+HGB修正模型'
};

/** 表格列头等空间有限处使用的短名 */
export const ALGORITHM_SHORT: Record<string, string> = {
  RF_LSTM: 'RF–LSTM',
  LightGBM: 'LightGBM',
  PINN: 'PINN',
  PB_HGB: 'PB–HGB'
};

/** 算法曲线的固定色序，深色背景下对比更清晰 */
export const ALGORITHM_COLORS = ['#e040fb', '#26c6da', '#ffd54f', '#a5d6a7'];

export function algorithmColor(name: string, index = 0): string {
  const fixed: Record<string, string> = {
    RF_LSTM: ALGORITHM_COLORS[0],
    LightGBM: ALGORITHM_COLORS[2],
    PINN: ALGORITHM_COLORS[1],
    PB_HGB: ALGORITHM_COLORS[3]
  };
  return fixed[name] ?? ALGORITHM_COLORS[index % ALGORITHM_COLORS.length];
}

/** 工作面压力分布默认窗口：300 刀压在半个屏宽内会糊成色带，100 刀能保留尖峰形态 */
export const SURFACE_WINDOW_CUTS = 100;

export const algorithmText = (name: string) => ALGORITHM_TEXT[name] ?? name;
export const algorithmShort = (name: string) => ALGORITHM_SHORT[name] ?? name;
