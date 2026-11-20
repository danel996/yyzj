// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { useScreenStore } from '@/store/modules/screen';
import InversionPanel from './InversionPanel.vue';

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

const N = 221;
const WIDTH = 386.75;

function vals(p = 35): number[] {
  return Array.from({ length: N }, () => p);
}

/** 实测窗口：第 from–to 刀，推进距离与刀号相同 */
function actualSurface(from: number, to: number) {
  const items = [];
  for (let cut = from; cut <= to; cut += 1) {
    items.push({
      cut_no: cut,
      distance_m: cut,
      cut_time: null,
      values: vals(),
      predicted: null,
      status: 'approved'
    });
  }
  return { n_supports: N, items, forecast: null };
}

/** 预测：从 firstCut 起连续 count 刀，gap 为标定跳过的刀数 */
function forecast(baseCut: number, firstCut: number, gap: number, count = 30) {
  const items = [];
  for (let h = 1; h <= count; h += 1) {
    items.push({
      horizon: h,
      cut_no: firstCut + h - 1,
      distance_m: firstCut + h - 1,
      values: vals(34)
    });
  }
  return {
    algorithm: 'LightGBM',
    title: 'LightGBM',
    base_cut: baseCut,
    base_distance_m: baseCut,
    gap_cuts: gap,
    items
  };
}

function setup(surface: unknown, mode: 'actual' | 'prediction') {
  const store = useScreenStore();
  store.settings = {
    review_mode: 'hybrid',
    train_every_n_cuts: 30,
    warn_mpa: 35,
    danger_mpa: 38,
    algorithms: ['RF_LSTM', 'LightGBM']
  };
  store.faces = [{ id: 'f1', support_spacing_m: 1.75 } as any];
  store.faceId = 'f1';
  store.nSupports = N;
  store.surfaceAlgorithm = 'LightGBM';
  store.surface = surface as any;
  return mount(InversionPanel, { props: { mode } });
}

function lastOption() {
  return chart.setOption.mock.calls.at(-1)?.[0] as Record<string, any>;
}

describe('InversionPanel 3D 曲面轴与悬停信息', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    chart.setOption.mockClear();
    chart.clear.mockClear();
  });

  it('标定后预测轴只覆盖预测行，缺口信息写进副标题', () => {
    const wrapper = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1227, 201) }, 'prediction');
    const option = lastOption();
    expect(option.xAxis3D.min).toBe(1227);
    expect(option.xAxis3D.max).toBe(1256);
    expect(wrapper.text()).toContain('跨缺口 201 刀');
    wrapper.unmount();
  });

  it('预测 tooltip 显示绝对推进距离、支架号与工作面总长', () => {
    const wrapper = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1227, 201) }, 'prediction');
    const option = lastOption();
    const support8 = ((7 + 0.5) / N) * WIDTH;
    const html = option.tooltip.formatter({
      value: [1231, support8, 34.4],
      seriesName: 'LightGBM 未来预测'
    });
    expect(html).toContain('未来第 5 刀（第 1231 刀）');
    expect(html).toContain('推进距离：1231.0 m');
    expect(html).toContain('支架 #8');
    expect(html).toContain('工作面长度：386.75 m');
    expect(html).toContain('顶板压力：<b>34.4 MPa</b>');
    wrapper.unmount();
  });

  it('实测轴用绝对推进距离，tooltip 与顶部推进距离一致', () => {
    const wrapper = setup(actualSurface(926, 1025), 'actual');
    const option = lastOption();
    expect(option.xAxis3D.min).toBe(926);
    expect(option.xAxis3D.max).toBe(1025);
    const html = option.tooltip.formatter({ value: [950, 1, 31], seriesName: '实测压力' });
    expect(html).toContain('第 950 刀');
    expect(html).toContain('推进距离：950.0 m');
    wrapper.unmount();
  });

  it('实测数据不足 50 m 时保留最小视角', () => {
    const wrapper = setup(actualSurface(100, 111), 'actual');
    const option = lastOption();
    expect(option.xAxis3D.min).toBe(100);
    expect(option.xAxis3D.max).toBe(150);
    wrapper.unmount();
  });

  it('0.865 m 刀步的预测轴精确贴合首尾距离', () => {
    const surface = {
      n_supports: 2,
      items: [],
      forecast: {
        algorithm: 'LightGBM',
        base_cut: 420,
        base_distance_m: 363.735,
        gap_cuts: 0,
        items: [
          { horizon: 1, cut_no: 421, distance_m: 364.6, values: [30, 31] },
          { horizon: 2, cut_no: 422, distance_m: 365.465, values: [30, 31] }
        ]
      }
    };
    const wrapper = setup(surface, 'prediction');
    const option = lastOption();
    expect(option.xAxis3D.min).toBe(364.6);
    expect(option.xAxis3D.max).toBe(365.465);
    wrapper.unmount();
  });

  it('x 轴名称与 tooltip 距离字段统一用「推进距离」', () => {
    const wrapper = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1227, 201) }, 'prediction');
    const option = lastOption();
    expect(option.xAxis3D.name).toBe('推进距离(m)');
    const html = option.tooltip.formatter({ value: [1231, 1, 34.4], seriesName: 'LightGBM 未来预测' });
    expect(html).toContain('推进距离：1231.0 m');
    expect(html).not.toContain('工作面距离');
    wrapper.unmount();
  });

  it('没有缺口时不显示跨缺口文字', () => {
    const wrapper = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1026, 0) }, 'prediction');
    expect(wrapper.text()).not.toContain('跨缺口');
    wrapper.unmount();
  });

  it('窗口从 30 刀变 10 刀只改轴量程，盒子与视角保持常量', () => {
    const wide = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1227, 201, 30) }, 'prediction');
    const wideOption = lastOption();
    expect(wideOption.grid3D.boxWidth).toBe(300);
    expect(wideOption.grid3D.boxDepth).toBe(90);
    expect(wideOption.grid3D.boxHeight).toBe(100);
    expect(wideOption.grid3D.viewControl.distance).toBe(305);
    wide.unmount();

    const narrow = setup({ ...actualSurface(926, 1025), forecast: forecast(1025, 1227, 201, 10) }, 'prediction');
    const narrowOption = lastOption();
    expect(narrowOption.xAxis3D.min).toBe(1227);
    expect(narrowOption.xAxis3D.max).toBe(1236);
    expect(narrowOption.grid3D.boxWidth).toBe(300);
    expect(narrowOption.grid3D.viewControl.distance).toBe(305);
    narrow.unmount();
  });
});
