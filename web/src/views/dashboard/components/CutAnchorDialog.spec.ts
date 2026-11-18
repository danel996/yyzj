// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';

/** 刀号标定对话框的 GET /faces/{id}/anchor 固定返回 */
const anchorInfo = vi.hoisted(() => ({
  face: '40109',
  last_cut: { cut_no: 5, distance_m: 4.325, cut_time: '2026-11-18 10:05:00',
              source: 'real', status: 'approved' },
  numbering: { confirmed_until_cut: 0, numbering_confirmed: 0, next_cut_no: 6,
               next_distance_m: 5.19, max_cut: 5, numbering: 'inferred' },
  recognizer: null,
  next_cut_no: 6,
  estimate: { hours: 4, production_hours: 2, nominal_minutes: 90, missed: 2,
              missed_min: 1, missed_max: 4, maintenance_now: false },
  suggested_cut: 7,
  anchors: [{ id: 1, anchor_cut: 4, anchor_distance_m: 3.46, mode: 'forward',
              operator: '张三', note: '班报核对', created_at: '2026-11-17 08:00:00' }],
  applied_live: false
}));

vi.mock('@/api', () => ({
  fetchCutAnchor: vi.fn(async () => anchorInfo),
  setCutAnchor: vi.fn(async (faceId: string, body: { anchor_cut: number }) => ({
    face: faceId, mode: 'forward', anchor_cut: body.anchor_cut,
    next_cut_no: body.anchor_cut + 1, next_distance_m: 6.055,
    changed: {}, numbering: anchorInfo.numbering, applied_live: true
  })),
  confirmNumbering: vi.fn(async (faceId: string) => ({
    face: faceId, confirmed_until_cut: 5, numbering: anchorInfo.numbering
  })),
  fetchOpcDecisions: vi.fn(async () => ({ items: [] })),
  fetchOpcMinutes: vi.fn(async () => ({ items: [] }))
}));

import CutAnchorDialog from './CutAnchorDialog.vue';

/** 刀号标定对话框文案（T6）：标题、输入“当前刀号”、保存提示、按钮。 */
describe('CutAnchorDialog 文案', () => {
  beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = '';
  });

  function mountDialog() {
    return mount(CutAnchorDialog, {
      attachTo: document.body,
      props: { modelValue: false, faceId: '40109' }
    });
  }

  async function open(wrapper: ReturnType<typeof mountDialog>) {
    await wrapper.setProps({ modelValue: true });
    await flushPromises();
  }

  it('标题为「刀号标定」，输入项叫「当前刀号」，按钮为「保存标定」', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('刀号标定');            // 标题（不再叫“刀号锚点”）
    expect(text).not.toContain('刀号锚点');
    expect(text).toContain('当前刀号');             // 输入框标签（不再叫“已完成到第”）
    expect(text).not.toContain('已完成到第');
    expect(text).toContain('保存标定');             // 按钮（不再叫“保存锚点”）
    expect(text).not.toContain('保存锚点');
    wrapper.unmount();
  });

  it('输入提示按新口径：保存后实测第 N 刀、预测第 N+1 刀', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('保存后：实测第 7 刀，预测第 8 刀');   // 建议值 7 的预览
    expect(text).toContain('最近标定');                // 列表标题（不再叫“最近锚点”）
    wrapper.unmount();
  });

  it('forward 预览用“当前刀 / 预测刀”的说法，不再出现“下一刀从第 N 刀继续”', async () => {
    const wrapper = mountDialog();
    await open(wrapper);
    const text = document.body.textContent ?? '';
    expect(text).toContain('当前刀第 7 刀');
    expect(text).toContain('预测第 8 刀');
    expect(text).not.toContain('下一刀从第');
    wrapper.unmount();
  });
});
