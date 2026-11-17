import type { FacePayload } from '@/api/types';

/** 目前仓库内可用的示例切刀模型；新建后可在配置里改成现场模型。 */
export const DEFAULT_ACTIVITY_MODEL = 'models/activity/alz/pressure_activity_model.joblib';

export interface FaceDefaults {
  id?: string;
  name?: string;
  n_supports?: number;
  step_m?: number;
  support_spacing_m?: number;
  face_length_m?: number;
  url?: string;
  tag?: 'opcua' | 'mock';
  refresh_seconds?: number;
  /** 仅 mock：每读一次前进的模拟秒数；现场必须为 0 */
  time_step_seconds?: number;
  model?: string;
  algorithms?: string[];
  /** 0/0 表示不启用检修窗口，用于 mock 连续回放。 */
  maintenance_start_hour?: number;
  maintenance_end_hour?: number;
}

/** 新建工作面预设：现场契约以 alz-opc-ua/03-opcua-client-demo.py 为准。 */
export interface FacePreset {
  key: string;
  label: string;
  hint: string;
  n_supports: number;
  step_m: number;
  support_spacing_m: number;
  tag: 'opcua' | 'mock';
  url: string;
  refresh_seconds: number;
}

export const FACE_PRESETS: FacePreset[] = [
  {
    key: 'alz',
    label: 'ALZ 现场（221 架）',
    hint: 'opc.tcp://192.168.54.22:60020 · 每刀 1.0 m · 60 s',
    n_supports: 221,
    step_m: 1,
    support_spacing_m: 1.75,
    tag: 'opcua',
    url: 'opc.tcp://192.168.54.22:60020',
    refresh_seconds: 60
  },
  {
    key: '40109',
    label: '40109 演示（172 架）',
    hint: 'opc.tcp://127.0.0.1:4890 · 每刀 0.865 m · 持续生成 · 5 分钟/次读取',
    n_supports: 172,
    step_m: 0.865,
    support_spacing_m: 1.75,
    tag: 'mock',
    url: 'opc.tcp://127.0.0.1:4890',
    refresh_seconds: 1
  }
];

export const DEFAULT_FACE_PRESET = FACE_PRESETS[0].key;

export function facePreset(key: string): FacePreset {
  return FACE_PRESETS.find((item) => item.key === key) ?? FACE_PRESETS[0];
}

/** 新建时可选算法；默认四算法全选，四算法全部就绪才允许进入大屏。 */
export const ALGORITHM_OPTIONS = ['RF_LSTM', 'LightGBM', 'PINN', 'PB_HGB'];
export const DEFAULT_ALGORITHMS = ['RF_LSTM', 'LightGBM', 'PINN', 'PB_HGB'];
export const DEFAULT_MAINTENANCE_START = 8;
export const DEFAULT_MAINTENANCE_END = 16;

/** 新建工作面的完整默认 payload；后端校验要求字段齐全。 */
export function blankFacePayload(defaults: FaceDefaults = {}): FacePayload {
  // 新建时 id 留空，由后端生成 face-0001；state 先用 pending 占位，后端会改写。
  const id = defaults.id || '';
  const stateId = id || 'pending';
  const n = defaults.n_supports ?? 172;
  const step = defaults.step_m ?? 0.865;
  const spacing = defaults.support_spacing_m ?? 1.75;
  const faceLength = defaults.face_length_m ?? Number((n * spacing).toFixed(3));
  const tag = defaults.tag || 'opcua';
  const refreshSeconds = defaults.refresh_seconds ?? (tag === 'mock' ? 1 : 60);
  return {
    id,
    name: defaults.name || id,
    n_supports: n,
    step_m: step,
    support_spacing_m: spacing,
    face_length_m: faceLength,
    history_xlsx: '',
    algorithms: [...(defaults.algorithms ?? DEFAULT_ALGORITHMS)],
    source: {
      type: 'opcua',
      url: defaults.url || (tag === 'mock' ? 'opc.tcp://127.0.0.1:4890' : 'opc.tcp://127.0.0.1:60020'),
      namespace_index: 2,
      timeout_seconds: 15,
      node_id_mode: 'string',
      node_id_template: 'ns={namespace};s=shields/{index}/sensor/{point_id}',
      index_start: 1,
      index_end: n,
      index_step: 1,
      points: ['左前立柱压力', '右前立柱压力'],
      point_ids: { 左前立柱压力: 'left_pressure1', 右前立柱压力: 'right_pressure1' },
      refresh_seconds: refreshSeconds,
      time_step_seconds: defaults.time_step_seconds ?? (tag === 'mock' ? 300 : 0),
      tag,
      enabled: true,
      security_policy: 'None',
      username: '',
      password: '',
      configured: false
    },
    recognizer: {
      model: defaults.model || DEFAULT_ACTIVITY_MODEL,
      state: `var/faces/${stateId}/recognizer_state.json`,
      decision_minutes: 5,
      start_cut: 1,
      base_distance_m: 0,
      maintenance_start_hour: defaults.maintenance_start_hour ?? (tag === 'mock' ? 0 : DEFAULT_MAINTENANCE_START),
      maintenance_end_hour: defaults.maintenance_end_hour ?? (tag === 'mock' ? 0 : DEFAULT_MAINTENANCE_END),
      pressure_min: 0,
      pressure_max: 85,
      fill_value: 30,
      // 仅 mock：合成数据很难达到现场模型 0.6 的活动阈值，演示用 0.35 保证能出刀；
      // 现场必须保留 null（沿用模型内置阈值），不要照抄。
      threshold: tag === 'mock' ? 0.35 : null,
      min_gap_bins: null,
      valid_ratio_min: null
    },
    revision: null
  };
}
