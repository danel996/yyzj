// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import type { FaceSummary } from '@/api/types';
import FaceCard from './FaceCard.vue';

const face = {
  id: '40109',
  name: '40109',
  n_supports: 172,
  step_m: 0.865,
  url: 'opc.tcp://127.0.0.1:40109',
  tag: 'mock',
  algorithms: ['LightGBM'],
  revision: 1,
  loaded: true,
  running: true,
  connected: true,
  maintenance_paused: false,
  model_ready: true,
  prediction_ready: { LightGBM: true },
  history_cuts: 400,
  history_imported: true,
  source_configured: true,
  pending_count: 0,
  last_read_at: null,
  last_error: null,
  restart_required: false,
  default: false,
  demo: { mock_state: 'finished' }
} as unknown as FaceSummary;

describe('FaceCard mock 演示', () => {
  it('显示 mock 已放完状态，并从菜单发出重新演示事件', async () => {
    const wrapper = mount(FaceCard, { props: { face } });
    expect(wrapper.text()).toContain('· mock · 已放完');

    const dropdown = wrapper.findComponent({ name: 'ElDropdown' });
    expect(dropdown.exists()).toBe(true);
    dropdown.vm.$emit('command', 'demo-reset');
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted('demo-reset')?.[0]?.[0]).toBe(face);
    wrapper.unmount();
  });
});
