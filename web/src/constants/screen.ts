import type { AlertLevel, ModelStatus, ReviewMode, ReviewStatus, TrainMode } from '@/api/types';

/** 状态/模式的中文名，用于表格与标签 */
export const STATUS_TEXT: Record<string, string> = {
  pending: '待审',
  approved: '已通过',
  auto_approved: '自动通过',
  rejected: '已驳回',
  active: '在线',
  candidate: '待上线',
  archived: '历史',
  finetune: '增量',
  full: '全量'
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
  hybrid: '混合（质检异常需人工）',
  manual: '人工（全部需审核）'
};

/** 待审原因（qc.review_reason）：拦截规则名统一显示为“质检拦截” */
export const REVIEW_REASON_TEXT: Record<string, string> = {
  invalid: '质检拦截',
  over_range: '质检拦截',
  order: '质检拦截',
  shape: '质检拦截',
  excluded: '质检拦截',
  blocked: '质检拦截',
  manual: '人工模式',
  excluded_ratio: '剔除占比',
  sampled: '抽样',
  regression: '模型回归',
  deviation: '偏差过大'
};

/** Element Plus 标签配色：待审原因 */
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
