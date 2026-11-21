import type { FacePayload } from '@/api/types';
import { ALGORITHM_ORDER } from '@/constants/screen';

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
  /** 仅 mock 演示面：演示出刀间隔（秒）；采集周期与业务时钟由后端推算 */
  demo_cut_seconds?: number;
  /** 仅 mock 演示面：业务刀间隔覆盖值（秒）；0 表示取历史中位数 */
  demo_interval_seconds?: number;
  algorithms?: string[];
  /** 识别器 ID（recognizers/ 目录名）；缺省用默认识别器 */
  recognizer_id?: string;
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
  recognizer_id: string;
  /** 演示出刀间隔（秒）；只有 mock 演示预设有，现场为 0 */
  demo_cut_seconds: number;
  /** 业务刀间隔覆盖值（秒）；0 表示取历史中位数 */
  demo_interval_seconds: number;
}

/** 现场默认识别器：40108 压力特征 + 模型；40086/40109 演示各用快照识别器。 */
export const DEFAULT_RECOGNIZER_ID = '40108-20261108';
export const DEMO_RECOGNIZER_ID = '40109-20261108';
export const MOCK_40086_RECOGNIZER_ID = '40086-20261108';
export const MOCK_40180_RECOGNIZER_ID = '40180-20261121';

/** 演示出刀间隔：默认 30 秒一刀，范围与后端 demo_pace 一致。 */
export const DEMO_CUT_SECONDS_DEFAULT = 30;
export const DEMO_CUT_SECONDS_MIN = 5;
export const DEMO_CUT_SECONDS_MAX = 600;
/** 每刀读几次（与后端 demo_pace.POLLS_PER_CUT 一致）：采集周期 = 出刀间隔 ÷ 6 */
export const DEMO_POLLS_PER_CUT = 6;

export function demoRefreshSeconds(cutSeconds: number): number {
  return Number(Math.max(0.2, cutSeconds / DEMO_POLLS_PER_CUT).toFixed(3));
}

export const FACE_PRESETS: FacePreset[] = [
  {
    key: 'alz',
    label: '40108 现场（221 架）',
    hint: 'opc.tcp://192.168.54.22:60020 · 每刀 1.0 m · 60 s',
    n_supports: 221,
    step_m: 1,
    support_spacing_m: 1.75,
    tag: 'opcua',
    url: 'opc.tcp://192.168.54.22:60020',
    refresh_seconds: 60,
    recognizer_id: DEFAULT_RECOGNIZER_ID,
    demo_cut_seconds: 0,
    demo_interval_seconds: 0
  },
  {
    key: '40086',
    label: '40086 演示（221 架，40108 数据）',
    hint: 'opc.tcp://127.0.0.1:40086 · 每刀 1.0 m · 回放真实第 1001–1025 刀 · 逐刀快照识别 · 默认 10 s 一刀',
    n_supports: 221,
    step_m: 1,
    support_spacing_m: 1.75,
    tag: 'mock',
    url: 'opc.tcp://127.0.0.1:40086',
    refresh_seconds: demoRefreshSeconds(10),
    recognizer_id: MOCK_40086_RECOGNIZER_ID,
    demo_cut_seconds: 10,
    demo_interval_seconds: 0
  },
  {
    key: '40109',
    label: '40109 演示（172 架）',
    hint: 'opc.tcp://127.0.0.1:40109 · 每刀 0.865 m · 回放真实第 401–422 刀 · 逐刀快照识别 · 默认 30 s 一刀',
    n_supports: 172,
    step_m: 0.865,
    support_spacing_m: 1.75,
    tag: 'mock',
    url: 'opc.tcp://127.0.0.1:40109',
    refresh_seconds: demoRefreshSeconds(DEMO_CUT_SECONDS_DEFAULT),
    recognizer_id: DEMO_RECOGNIZER_ID,
    demo_cut_seconds: DEMO_CUT_SECONDS_DEFAULT,
    demo_interval_seconds: 0
  },
  {
    key: '40180',
    label: '40180 演示（221 架，40108 数据，标定验收）',
    hint: 'opc.tcp://127.0.0.1:40180 · 每刀 1.0 m · 回放第 801–1000 刀 · 5 s 一刀 · 业务间隔 1 h · 逐刀快照识别',
    n_supports: 221,
    step_m: 1,
    support_spacing_m: 1.75,
    tag: 'mock',
    url: 'opc.tcp://127.0.0.1:40180',
    refresh_seconds: demoRefreshSeconds(5),
    recognizer_id: MOCK_40180_RECOGNIZER_ID,
    demo_cut_seconds: 5,
    demo_interval_seconds: 3600
  }
];

export const DEFAULT_FACE_PRESET = FACE_PRESETS[0].key;

export function facePreset(key: string): FacePreset {
  return FACE_PRESETS.find((item) => item.key === key) ?? FACE_PRESETS[0];
}

/** 新建时可选算法；默认四算法全选，四算法全部就绪才允许进入大屏。 */
export const ALGORITHM_OPTIONS = [...ALGORITHM_ORDER];
export const DEFAULT_ALGORITHMS = [...ALGORITHM_ORDER];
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
  // 演示出刀间隔只给 mock 面；设置后采集周期按 ÷6 推算、模拟时间步进置 0（后端同样会改写）
  const demoCut = tag === 'mock' ? Number(defaults.demo_cut_seconds ?? 0) : 0;
  const refreshSeconds = demoCut > 0
    ? demoRefreshSeconds(demoCut)
    : defaults.refresh_seconds ?? (tag === 'mock' ? 1 : 60);
  const timeStep = demoCut > 0 ? 0 : defaults.time_step_seconds ?? (tag === 'mock' ? 300 : 0);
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
      url: defaults.url || (tag === 'mock' ? 'opc.tcp://127.0.0.1:40109' : 'opc.tcp://127.0.0.1:60020'),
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
      minutes_keep_days: 90,
      time_step_seconds: timeStep,
      demo_cut_seconds: demoCut,
      demo_interval_seconds: demoCut > 0
        ? Number(defaults.demo_interval_seconds ?? 0)
        : 0,
      tag,
      enabled: true,
      security_policy: 'None',
      username: '',
      password: '',
      configured: false
    },
    recognizer: {
      id: defaults.recognizer_id || DEFAULT_RECOGNIZER_ID,
      state: `var/faces/${stateId}/recognizer_state.json`,
      decision_minutes: 5,
      start_cut: 1,
      base_distance_m: 0,
      maintenance_start_hour: defaults.maintenance_start_hour ?? (tag === 'mock' ? 0 : DEFAULT_MAINTENANCE_START),
      maintenance_end_hour: defaults.maintenance_end_hour ?? (tag === 'mock' ? 0 : DEFAULT_MAINTENANCE_END),
      pressure_min: 0,
      pressure_max: 85,
      fill_value: 30,
      // 沿用识别模型内置阈值；不要为凑出刀去调低（mock 已改为回放真实数据）
      threshold: null,
      min_gap_bins: null,
      valid_ratio_min: null
    },
    revision: null
  };
}

/**
 * 按工作面名称猜识别器：识别器 ID 形如“工作面号-日期”，名称里含该工作面号就选它；
 * 同一工作面号有多个日期时取日期最新的；都不匹配返回 null（调用方回退默认识别器）。
 */
export function guessRecognizerId(name: string, ids: string[]): string | null {
  const text = name.trim();
  if (!text) return null;
  const hits = ids.filter((id) => {
    const face = id.split('-')[0];
    return face && text.includes(face);
  });
  if (!hits.length) return null;
  // 先按工作面号长度（更具体的优先），再按 ID 字典序（日期新的在后）
  hits.sort((a, b) => a.split('-')[0].length - b.split('-')[0].length || a.localeCompare(b));
  return hits[hits.length - 1];
}
