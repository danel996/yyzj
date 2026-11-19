// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { useScreenStore } from '@/store/modules/screen';
import HydraulicPanel from './HydraulicPanel.vue';

const chart = vi.hoisted(() => ({
  setOption: vi.fn(),
  clear: vi.fn(),
  resize: vi.fn(),
  onLegendSelectChanged: vi.fn(),
  getInstance: vi.fn()
}));

vi.mock('@/composables/useECharts', () => ({
  useECharts: () => chart
}));

function wait(ms = 320) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

describe('HydraulicPanel 空态后重绘', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    chart.setOption.mockClear();
    chart.clear.mockClear();
  });

  it('切面清空后新面数据回来必须整图重建，不能只合并 xAxis/series', async () => {
    const store = useScreenStore();
    store.settings = { review_mode: 'hybrid', train_every_n_cuts: 30, warn_mpa: 35, danger_mpa: 38, algorithms: [] };
    store.liveReading = { cut_no: 1025, values: [30, 31, 32] } as any;

    const wrapper = mount(HydraulicPanel, { props: { mode: 'actual' } });
    await wait();
    expect(chart.setOption).toHaveBeenCalled();

    // 与 store.setFace() 完全一致的切面动作：清空上一面的 live/reading/prediction
    store.resetFaceState();
    await wait();
    expect(chart.clear).toHaveBeenCalled();

    // 同结构数据回来：必须是带 yAxis/grid 的整图配置，而不是只合并 xAxis/series
    chart.setOption.mockClear();
    store.liveReading = { cut_no: 1025, values: [30, 31, 32] } as any;
    await wait();
    const option = chart.setOption.mock.calls.at(-1)?.[0] as Record<string, any>;
    expect(option?.backgroundColor).toBe('transparent');
    expect(option?.yAxis).toBeTruthy();
    wrapper.unmount();
  });
});
