/** 工作面状态、概览计数与筛选的唯一口径。首页以外的页面不要另写一套判断。 */
import type { FaceSummary } from '@/api/types';

export type FaceTone = 'safe' | 'warn' | 'danger' | 'idle';
export type FaceStateKey = 'restart' | 'maintenance' | 'noModel' | 'reconnecting' | 'running' | 'connected' | 'idle';
export type FaceTodoAction = 'restart' | 'init';

export interface FaceTodo {
  /** 面向操作人员的下一步说明 */
  text: string;
  /** 卡片需要触发的动作 */
  action: FaceTodoAction;
  /** 动作按钮文案 */
  label: string;
  tone: FaceTone;
}

export interface FaceState {
  key: FaceStateKey;
  label: string;
  tone: FaceTone;
  todo?: FaceTodo;
}

/**
 * 主状态：自上而下命中即停。
 * 顺序修正了两处历史问题：检修优先于已连接；!loaded 统一归入待重启。
 */
export function resolveFaceState(face: FaceSummary): FaceState {
  if (!face.loaded || face.restart_required) {
    return {
      key: 'restart',
      label: '待重启',
      tone: 'warn',
      todo: {
        text: '配置已保存，需重启 serve 生效',
        action: 'restart',
        label: '立即重启',
        tone: 'warn'
      }
    };
  }
  if (face.maintenance_paused) {
    return { key: 'maintenance', label: '检修暂停', tone: 'idle' };
  }
  if (!face.model_ready) {
    return {
      key: 'noModel',
      label: '模型缺失',
      tone: 'danger',
      todo: {
        text: '缺少切刀模型，无法预测下一刀',
        action: 'init',
        label: '去初始化',
        tone: 'warn'
      }
    };
  }
  if (face.running && face.connected) {
    return { key: 'running', label: '采集中', tone: 'safe' };
  }
  if (face.running) {
    return { key: 'reconnecting', label: '重连中', tone: 'warn' };
  }
  if (face.connected) {
    return { key: 'connected', label: '已连接', tone: 'safe' };
  }
  return { key: 'idle', label: '未运行', tone: 'idle' };
}

/**
 * 训练动作按钮文案的唯一口径：从未提交 → 开始训练；失败/取消 → 重新训练；部分就绪 → 重试未就绪算法。
 * 提示语里引用按钮名时也用它，避免“刚导入历史就提示重新训练”。
 */
export function trainingActionLabel(state?: string | null): string {
  if (state === 'partial') return '重试未就绪算法';
  if (state === 'failed' || state === 'cancelled') return '重新训练';
  return '开始训练';
}

/** 进入大屏的前置条件；返回空字符串表示可进入。 */
export function enterBlockReason(face: FaceSummary): string {
  if (!face.loaded) return '该工作面尚未加载到当前 serve，请先重启 serve';
  if (face.restart_required) return '配置已保存，需重启 serve 后进入';
  if (!face.model_ready) return '缺少切刀模型，请先去初始化';
  if (face.ready === false && face.onboarding && face.onboarding !== 'draft') {
    return face.reason || `训练未完成（${face.onboarding}）`;
  }
  const training = face.training;
  if (training) {
    if (training.state === 'running' && training.ready < training.total) {
      return `正在训练 ${training.ready}/${training.total}，完成后可进入大屏`;
    }
    if (training.total === 0) return '该工作面没有启用算法，请重建工作面';
    if (training.ready < training.total) {
      if (training.state === 'not_started') return '训练尚未开始，请先在首页点击“开始训练”';
      if (training.state === 'failed' || training.state === 'cancelled') {
        return '训练未完成，请先在首页重新训练';
      }
      if (training.state === 'partial') {
        return `部分算法未就绪（${training.ready}/${training.total}），请先重试`;
      }
      return `训练未完成（${training.ready}/${training.total}）`;
    }
    return '';
  }
  const ready = Object.values(face.prediction_ready || {});
  if (!ready.some(Boolean)) return '模型尚未训练完成';
  return '';
}

/** 大屏入口与“训练”步骤的唯一判定：所选算法必须全部就绪。 */
export interface FaceEntryState {
  loaded?: boolean;
  restart_required?: boolean;
  model_ready?: boolean;
  ready?: boolean;
  onboarding?: string;
  algorithms?: string[];
  prediction_ready?: Record<string, boolean>;
  training?: FaceSummary['training'];
}

export function entryAllowed(face: FaceEntryState): boolean {
  if (!face.loaded || face.restart_required || !face.model_ready) return false;
  if (face.ready === false && face.onboarding && face.onboarding !== 'draft') return false;
  const training = face.training;
  if (training) return training.total > 0 && training.ready >= training.total;
  const selected = face.algorithms || [];
  const ready = face.prediction_ready || {};
  if (selected.length) return selected.every((alg) => Boolean(ready[alg]));
  return Object.values(ready).some(Boolean);
}

export function isRestartPending(face: FaceSummary): boolean {
  return !face.loaded || Boolean(face.restart_required);
}

export type FaceSetupStepKey = 'opc' | 'history' | 'train';
export type FaceNextAction = 'opc' | 'history' | 'train' | 'restart' | 'none';

export interface FaceSetupStep {
  key: FaceSetupStepKey;
  label: string;
  done: boolean;
}

export interface FaceSetup {
  steps: FaceSetupStep[];
  /** 卡片主按钮下一步；全部步骤完成后为 none，进入大屏由系统级入口负责 */
  next: FaceNextAction;
  allDone: boolean;
}

/**
 * 首页部署流程：OPC 连接 → 导入历史 → 训练模型。
 * “训练模型”完成口径：所选算法全部就绪（training.ready === training.total）。
 */
export function resolveFaceSetup(face: FaceSummary): FaceSetup {
  const historyDone = Boolean(face.history_imported) || (face.history_cuts ?? 0) > 0;
  const selected = face.algorithms || [];
  const readyMap = face.prediction_ready || {};
  const modelDone = face.training
    ? face.training.total > 0 && face.training.ready >= face.training.total
    : selected.length
      ? selected.every((alg) => Boolean(readyMap[alg]))
      : Object.values(readyMap).some(Boolean);
  const steps: FaceSetupStep[] = [
    { key: 'opc', label: 'OPC连接', done: Boolean(face.source_configured) },
    { key: 'history', label: '历史数据', done: historyDone },
    { key: 'train', label: '训练模型', done: modelDone }
  ];
  let next: FaceNextAction = 'none';
  if (!face.source_configured) next = 'opc';
  else if (!face.loaded || face.restart_required) next = 'restart';
  else if (!historyDone) next = 'history';
  else if (!modelDone) next = 'train';
  return { steps, next, allDone: steps.every((step) => step.done) };
}

export const FACE_NEXT_LABELS: Record<Exclude<FaceNextAction, 'none'>, string> = {
  opc: '配置 OPC',
  history: '导入历史数据',
  train: '训练模型',
  restart: '重启 serve 加载'
};

export interface FaceCounts {
  total: number;
  connected: number;
  running: number;
  maintenance: number;
  restart: number;
  noModel: number;
  pending: number;
  /** 至少有一个工作面返回了 pending_count */
  pendingKnown: boolean;
}

export function summarizeFaces(faces: FaceSummary[]): FaceCounts {
  let pending = 0;
  let pendingKnown = false;
  for (const face of faces) {
    if (typeof face.pending_count === 'number' && Number.isFinite(face.pending_count)) {
      pending += face.pending_count;
      pendingKnown = true;
    }
  }
  return {
    total: faces.length,
    connected: faces.filter((f) => f.connected).length,
    running: faces.filter((f) => f.running).length,
    maintenance: faces.filter((f) => f.maintenance_paused).length,
    restart: faces.filter(isRestartPending).length,
    noModel: faces.filter((f) => !f.model_ready).length,
    pending,
    pendingKnown
  };
}
