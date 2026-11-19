import { describe, expect, it } from 'vitest';
import type { FaceSummary, FaceTraining } from '@/api/types';
import { enterBlockReason, entryAllowed, resolveFaceSetup, resolveFaceState, summarizeFaces, trainingActionLabel } from './faceState';

function training(overrides: Partial<FaceTraining> = {}): FaceTraining {
  return {
    state: 'done',
    job_id: 1,
    job_status: 'succeeded',
    progress: 1,
    message: null,
    ready: 3,
    total: 3,
    missing: [],
    retryable: false,
    ...overrides
  };
}

function face(overrides: Partial<FaceSummary> = {}): FaceSummary {
  return {
    id: 'face-0001',
    name: '40109',
    n_supports: 172,
    step_m: 0.865,
    url: 'opc.tcp://127.0.0.1:40109',
    tag: 'opcua',
    algorithms: ['RF_LSTM', 'LightGBM', 'PB_HGB'],
    revision: 1,
    loaded: true,
    running: true,
    connected: true,
    maintenance_paused: false,
    model_ready: true,
    prediction_ready: { RF_LSTM: true, LightGBM: true, PB_HGB: true },
    training: training(),
    history_cuts: 422,
    history_imported: true,
    source_configured: true,
    last_read_at: '2026-11-15T15:00:00',
    last_error: null,
    restart_required: false,
    default: true,
    ...overrides
  };
}

describe('resolveFaceState', () => {
  it('shows reconnecting when the OPC task is alive but disconnected', () => {
    const state = resolveFaceState(face({ connected: false }));
    expect(state.key).toBe('reconnecting');
    expect(state.label).toBe('重连中');
  });

  it('shows collecting only when connected and running', () => {
    const state = resolveFaceState(face({ connected: true, running: true }));
    expect(state.key).toBe('running');
    expect(state.label).toBe('采集中');
  });
});

describe('entryAllowed', () => {
  it('requires a loaded work face with a cut model', () => {
    expect(entryAllowed(face({ loaded: false }))).toBe(false);
    expect(entryAllowed(face({ restart_required: true }))).toBe(false);
    expect(entryAllowed(face({ model_ready: false }))).toBe(false);
  });

  it('allows entry only when every selected algorithm is ready', () => {
    expect(entryAllowed(face())).toBe(true);
    expect(
      entryAllowed(
        face({
          training: training({
            state: 'running',
            job_status: 'running',
            progress: 0.66,
            ready: 2,
            total: 3,
            missing: ['PB_HGB']
          })
        })
      )
    ).toBe(false);
  });

  it('rejects a face without any enabled algorithm', () => {
    expect(entryAllowed(face({ algorithms: [], training: training({ total: 0, ready: 0 }) }))).toBe(
      false
    );
  });

  it('falls back to prediction_ready when training state is absent', () => {
    const legacy: Pick<FaceSummary, 'training' | 'algorithms'> = {
      training: null,
      algorithms: ['RF_LSTM', 'LightGBM']
    };
    expect(
      entryAllowed(face({ ...legacy, prediction_ready: { RF_LSTM: true, LightGBM: true } }))
    ).toBe(true);
    expect(
      entryAllowed(face({ ...legacy, prediction_ready: { RF_LSTM: true, LightGBM: false } }))
    ).toBe(false);
  });
});

describe('enterBlockReason', () => {
  it('explains a running training before entry', () => {
    const reason = enterBlockReason(
      face({
        training: training({
          state: 'running',
          job_status: 'running',
          ready: 1,
          total: 3,
          missing: ['LightGBM', 'PB_HGB']
        })
      })
    );
    expect(reason).toContain('正在训练 1/3');
  });

  it('returns empty string when entry is allowed', () => {
    expect(enterBlockReason(face())).toBe('');
  });
});

describe('resolveFaceSetup', () => {
  it('shows three steps without the create step', () => {
    const setup = resolveFaceSetup(face());
    expect(setup.steps.map((step) => step.label)).toEqual(['OPC连接', '历史数据', '训练模型']);
    expect(setup.steps.every((step) => step.done)).toBe(true);
    expect(setup.next).toBe('none');
    expect(setup.allDone).toBe(true);
  });

  it('points at the next unfinished step', () => {
    expect(resolveFaceSetup(face({ source_configured: false })).next).toBe('opc');
    expect(
      resolveFaceSetup(face({ restart_required: true, source_configured: true })).next
    ).toBe('restart');
    expect(resolveFaceSetup(face({ history_imported: false, history_cuts: 0 })).next).toBe(
      'history'
    );
    expect(
      resolveFaceSetup(
        face({ training: training({ state: 'partial', ready: 2, total: 3, missing: ['PB_HGB'] }) })
      ).next
    ).toBe('train');
  });
});

describe('summarizeFaces', () => {
  it('counts connection, maintenance and pending cuts', () => {
    const counts = summarizeFaces([
      face(),
      face({ id: 'face-0002', connected: false, running: false, pending_count: 4 }),
      face({ id: 'face-0003', maintenance_paused: true, model_ready: false, pending_count: 2 })
    ]);
    expect(counts.total).toBe(3);
    expect(counts.connected).toBe(2);
    expect(counts.running).toBe(2);
    expect(counts.maintenance).toBe(1);
    expect(counts.noModel).toBe(1);
    expect(counts.pending).toBe(6);
    expect(counts.pendingKnown).toBe(true);
  });
});

describe('trainingActionLabel', () => {
  it('刚导入历史（未提交）是开始训练，失败/取消才是重新训练', () => {
    expect(trainingActionLabel('not_started')).toBe('开始训练');
    expect(trainingActionLabel(undefined)).toBe('开始训练');
    expect(trainingActionLabel('failed')).toBe('重新训练');
    expect(trainingActionLabel('cancelled')).toBe('重新训练');
    expect(trainingActionLabel('partial')).toBe('重试未就绪算法');
  });
});
