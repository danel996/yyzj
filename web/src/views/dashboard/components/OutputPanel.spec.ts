// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import type { Prediction } from '@/api/types';
import { useScreenStore } from '@/store/modules/screen';
import OutputPanel from './OutputPanel.vue';

function wait(ms = 80) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function nextCutPrediction(overrides: Partial<Prediction> = {}): Prediction {
  return {
    model_version: 'v0009',
    base_cut: 420,
    target_cut: 421,
    values: [32, 33],
    series: [{ algorithm: 'RF_LSTM', title: 'RF_LSTM', version: 'v0009', values: [32, 33] }],
    ...overrides
  };
}

describe('OutputPanel 下一刀预测', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('显示当前刀实测与下一刀预测，不显示偏差列', async () => {
    const store = useScreenStore();
    store.reading = { cut_no: 420, distance_m: 360, cut_time: '', values: [30, 31] };
    store.liveReading = { cut_no: 420, values: [30, 31] };
    store.prediction = nextCutPrediction();
    store.selectedAlgorithms = ['RF_LSTM'];

    const wrapper = mount(OutputPanel);
    await wait();

    expect(wrapper.text()).toContain('#420 实测 vs #421 预测（基准 #420）');
    expect(wrapper.text()).toContain('30.0 MPa');
    expect(wrapper.text()).toContain('32.0 MPa');
    expect(wrapper.text()).not.toContain('偏差');
    wrapper.unmount();
  });

  it('勾选算法没有下一刀预测时显示暂无预测', async () => {
    const store = useScreenStore();
    store.reading = { cut_no: 420, distance_m: 360, cut_time: '', values: [30] };
    store.prediction = nextCutPrediction();
    store.selectedAlgorithms = ['PINN'];

    const wrapper = mount(OutputPanel);
    await wait();

    expect(wrapper.text()).toContain('暂无预测');
    wrapper.unmount();
  });
});
