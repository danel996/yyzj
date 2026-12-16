// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import type { CutAnchorInfo, OpcHeatmap } from '@/api/types';

/** GET /faces/{id}/anchor 的返回：库内末刀 5，未标定（当前刀 = 末刀） */
const state = vi.hoisted(() => ({
  info: null as unknown as CutAnchorInfo,
  heatmap: null as unknown as OpcHeatmap,
  heatmapError: '',
  decisions: [] as Array<Record<string, unknown>>
}));

const api = vi.hoisted(() => ({
  fetchCutAnchor: vi.fn(async () => state.info),
  fetchOpcHeatmap: vi.fn(async () => {
    if (state.heatmapError) throw new Error(state.heatmapError);
    return state.heatmap;
  }),
  fetchOpcDecisions: vi.fn(async () => ({ face: '40109', items: state.decisions })),
  setCutAnchor: vi.fn(async (faceId: string, body: { anchor_cut: number }) => ({
    face: faceId, anchor_cut: body.anchor_cut,
    next_cut_no: body.anchor_cut + 1, next_distance_m: 6.055, applied_live: true
  }))
}));

vi.mock('@/api', () => api);

/** jsdom 没有 canvas：只记录交给 ECharts 的配置 */
const chart = vi.hoisted(() => ({ setOption: vi.fn(), clear: vi.fn(), resize: vi.fn() }));
vi.mock('@/composables/useECharts', () => ({ useECharts: () => chart }));

import CutAnchorDialog from './CutAnchorDialog.vue';

function heatmap(overrides: Partial<OpcHeatmap> = {}): OpcHeatmap {
  return {
    face: '40109',
    side: 'left',
    bin_minutes: 5,
    start: '2026-11-16 10:05:00',
    end: '2026-11-18 10:05:00',
    n_supports: 3,
    times: ['2026-11-18 10:00:00', '2026-11-18 10:05:00'],
    values: [[3, 30, null], [45, 40, 38]],
    minute_count: 2880,
    coverage: 1,
    cuts: [{ cut_no: 5, cut_time: '2026-11-18 10:05:00', distance_m: 4.3, bin: 1 }],
    anchors: [],
    ...overrides
  };
}

function info(overrides: Partial<CutAnchorInfo> = {}): CutAnchorInfo {
  return {
    face: '40109',
    last_cut: { cut_no: 5, cut_time: '2026-11-18 10:05:00' },
    max_cut: 5,
    current_cut: 5,
    next_cut_no: 6,
    min_anchor_cut: 6,
    applied_live: false,
    ...overrides
  };
}

/** 刀号标定对话框：只填现场已推进到的刀号，必须大于系统里已有的末刀。 */
describe('CutAnchorDialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    state.info = info();
    state.heatmap = heatmap();
    state.heatmapError = '';
    state.decisions = [];
    api.setCutAnchor.mockClear();
    api.fetchOpcHeatmap.mockClear();
    chart.setOption.mockClear();
  });

  function mountDialog() {
    return mount(CutAnchorDialog, {
      attachTo: document.body,
      props: { modelValue: false, faceId: '40109' }
    });
  }

  async function open(wrapper: ReturnType<typeof mountDialog>) {
    await wrapper.setProps({ modelValue: true });
    // 热力图是按需加载的异步组件，等它挂载并发出请求后再断言
    await vi.waitFor(() => expect(api.fetchOpcHeatmap).toHaveBeenCalled());
    await flushPromises();
  }

  function input(): HTMLInputElement {
    return document.body.querySelector('.el-input-number input') as HTMLInputElement;
  }

  function button(label: string): HTMLButtonElement {
    return [...document.body.querySelectorAll('button')]
      .find((b) => b.textContent?.trim() === label) as HTMLButtonElement;
  }

  it('只有现状、现场已推进到的刀号和保存效果，按钮只有取消 / 保存', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('刀号标定');
    expect(text).toContain('系统已处理到第 5 刀，预测第 6 刀');
    expect(text).toContain('现场已推进到');
    expect(text).toContain('刀号必须大于已有数据的最新一刀（第 5 刀）');
    expect(text).toContain('预填值不代表系统建议');
    for (const gone of ['操作人', '备注', '生效方式', '回溯', '建议值', '最近标定', '确认编号', '推断']) {
      expect(text).not.toContain(gone);
    }
    expect(button('取消')).toBeTruthy();
    expect(button('保存')).toBeTruthy();
    wrapper.unmount();
  });

  it('未标定时默认填末刀 + 1，预览处理结果', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    expect(input().value).toBe('6');
    expect(document.body.textContent).toContain('保存后：系统已处理到第 6 刀，下一刀预测第 7 刀');
    wrapper.unmount();
  });

  it('标定过（当前刀领先末刀）时默认填当前刀', async () => {
    state.info = info({ current_cut: 420, next_cut_no: 421 });
    const wrapper = mountDialog();
    await open(wrapper);
    expect(input().value).toBe('420');
    wrapper.unmount();
  });

  it('保存只提交 anchor_cut', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    button('保存').click();
    await flushPromises();
    expect(api.setCutAnchor).toHaveBeenCalledWith('40109', { anchor_cut: 6 });
    expect(wrapper.emitted('saved')).toBeTruthy();
    wrapper.unmount();
  });

  it('打开时按当前面取最近 48 小时左前立柱热力图并画出来', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    expect(api.fetchOpcHeatmap).toHaveBeenCalledWith('40109', { side: 'left', hours: 48 });
    expect(chart.setOption).toHaveBeenCalled();
    const option = chart.setOption.mock.calls.at(-1)![0];
    expect(option.series[0].type).toBe('heatmap');
    // null 格不画
    expect(option.series[0].data).toHaveLength(5);
    expect(document.body.textContent).toContain('每格 5 分钟');
    wrapper.unmount();
  });

  it('没有分钟数据时提示，标定表单照常可用', async () => {
    state.heatmap = heatmap({ minute_count: 0, coverage: 0, values: [[null, null, null]] });
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('该时段无 OPC 分钟数据');
    expect(input().value).toBe('6');
    button('保存').click();
    await flushPromises();
    expect(api.setCutAnchor).toHaveBeenCalledWith('40109', { anchor_cut: 6 });
    wrapper.unmount();
  });

  it('没有压力数据也显示导入的累计刀数校正锚点', async () => {
    state.heatmap = heatmap({ minute_count: 0, coverage: 0, values: [[null, null, null]],
      corrections: [{ time: '2026-11-18 10:00:00', count: 800, bin: 0 }] });
    const wrapper = mountDialog();
    await open(wrapper);
    const option = chart.setOption.mock.calls.at(-1)![0];
    expect(option.series[3].data.some((tick: any) => tick.name === '校正累计 800 刀')).toBe(true);
    expect(document.body.textContent).toContain('仅显示刀数校正锚点');
    expect(document.body.querySelector('.chart.hidden')).toBeNull();
    wrapper.unmount();
  });

  it('分钟数据稀疏时提示“仅供参考”', async () => {
    state.heatmap = heatmap({ coverage: 0.05 });
    const wrapper = mountDialog();
    await open(wrapper);
    expect(document.body.textContent).toContain('分钟数据不足，轨迹仅供参考');
    wrapper.unmount();
  });

  it('数据只覆盖窗口后段时，横轴缩到有数据的时段并说明原因', async () => {
    state.heatmap = heatmap({
      times: [
        '2026-11-18 09:50:00', '2026-11-18 09:55:00',
        '2026-11-18 10:00:00', '2026-11-18 10:05:00'
      ],
      values: [[null, null, null], [null, null, null], [45, 40, 38], [40, 39, 38]],
      minute_count: 10,
      coverage: 0.01,
      cuts: [{ cut_no: 5, cut_time: '2026-11-18 10:05:00', distance_m: 4.3, bin: 3 }],
      anchors: []
    });
    const wrapper = mountDialog();
    await open(wrapper);
    const option = chart.setOption.mock.calls.at(-1)![0];
    expect(option.xAxis.data).toEqual(['11-18 10:00', '11-18 10:05']);
    const text = document.body.textContent ?? '';
    expect(text).toContain('只有 11-18 10:00 – 11-18 10:10 有 OPC 分钟数据');
    expect(text).toContain('横轴已缩到这段');
    expect(text).toContain('分钟数据不足，轨迹仅供参考');
    wrapper.unmount();
  });

  it('热力图读取失败只影响图，表单仍可用', async () => {
    state.heatmapError = '服务端错误';
    const wrapper = mountDialog();
    await open(wrapper);
    expect(document.body.textContent).toContain('服务端错误');
    expect(button('保存').disabled).toBe(false);
    wrapper.unmount();
  });

  it('停机片画成灰带并在提示里说明，不是 0–5 MPa 的白色低压轨迹', async () => {
    state.heatmap = heatmap({
      times: [
        '2026-11-18 10:00:00', '2026-11-18 10:05:00',
        '2026-11-18 10:10:00', '2026-11-18 10:15:00'
      ],
      values: [[40, 39, 38], [0.2, 0.3, 0.1], [null, null, null], [38, 39, 40]],
      minute_count: 20,
      coverage: 0.05,
      low_mpa: 5,
      stalled: [1],
      interruptions: [{ from: 2, to: 2 }]
    });
    const wrapper = mountDialog();
    await open(wrapper);
    const option = chart.setOption.mock.calls.at(-1)![0];
    expect(option.series[2].data).toEqual([[1, 1]]);
    const text = document.body.textContent ?? '';
    expect(text).toContain('整面压力都低于 5 MPa');
    expect(text).toContain('停机或无有效读数');
    expect(text).toContain('没有采到分钟数据');
    wrapper.unmount();
  });

  it('显示最近一次判刀状态，解释为什么刀号不动', async () => {
    state.decisions = [{
      判断时间: '2026-11-21 10:25:00',
      活动概率: 0.32,
      有效支架比例: 0.95,
      状态: '未满足新的候选进刀触发条件'
    }];
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('最近一次判刀 11-21 10:25');
    expect(text).toContain('活动概率 0.32');
    expect(text).toContain('有效支架 95%');
    expect(text).toContain('未满足新的候选进刀触发条件');
    wrapper.unmount();
  });

  it('判刀状态取不到时不影响看图', async () => {
    api.fetchOpcDecisions.mockRejectedValueOnce(new Error('404'));
    const wrapper = mountDialog();
    await open(wrapper);
    expect(chart.setOption).toHaveBeenCalled();
    expect(document.body.textContent).not.toContain('最近一次判刀');
    wrapper.unmount();
  });
});
