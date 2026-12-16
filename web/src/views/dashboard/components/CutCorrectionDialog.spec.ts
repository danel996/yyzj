// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import CutCorrectionDialog from './CutCorrectionDialog.vue';

const preview = { anchors: [{ time: '2026-12-01 08:00:00', count: 800 }], token: 'snapshot',
  changes: [], changed: 0, errors: [] as string[], can_apply: true, next_cut_no: 801, next_distance_m: 800 };
const api = vi.hoisted(() => ({
  fetchCutCorrection: vi.fn(async () => ({ anchors: [] })),
  fetchTrainer: vi.fn(async () => ({ running: false })),
  previewCutCorrection: vi.fn(), applyCutCorrection: vi.fn(),
  fetchCutCorrectionTemplate: vi.fn(), stopTrainer: vi.fn()
}));
vi.mock('@/api', () => api);

describe('累计刀数校正', () => {
  beforeEach(() => { vi.clearAllMocks(); api.previewCutCorrection.mockResolvedValue(preview);
    api.applyCutCorrection.mockResolvedValue({ ...preview, backup: 'backup.db' }); });
  async function open() {
    const wrapper = mount(CutCorrectionDialog, { attachTo: document.body,
      props: { modelValue: false, faceId: '40109' } });
    await wrapper.setProps({ modelValue: true }); await flushPromises();
    return wrapper;
  }
  function button(label: string) {
    return [...document.body.querySelectorAll('button')].find(b => b.textContent?.trim() === label)!;
  }
  async function upload() {
    const input = document.body.querySelector('input[type=file]') as HTMLInputElement;
    Object.defineProperty(input, 'files', { configurable: true, value: [new File(['xlsx'], 'counts.xlsx')] });
    input.dispatchEvent(new Event('change')); await flushPromises();
  }
  it('上传只预览，点击应用才改号并刷新父组件', async () => {
    const wrapper = await open(); await upload();
    expect(api.previewCutCorrection).toHaveBeenCalledWith(expect.any(File), '40109');
    expect(api.applyCutCorrection).not.toHaveBeenCalled();
    button('应用校正').click(); await flushPromises();
    expect(api.applyCutCorrection).toHaveBeenCalledWith(preview, '40109');
    expect(wrapper.emitted('saved')).toHaveLength(1);
    wrapper.unmount();
  });
  it('冲突禁止应用，上传失败后旧预览失效', async () => {
    api.previewCutCorrection.mockResolvedValueOnce({ ...preview, can_apply: false, errors: ['刀号冲突'] });
    const wrapper = await open(); await upload();
    expect(button('应用校正').disabled).toBe(true);
    expect(document.body.textContent).toContain('刀号冲突');
    api.previewCutCorrection.mockRejectedValueOnce(new Error('格式错误'));
    await upload();
    expect(button('应用校正').disabled).toBe(true);
    expect(document.body.textContent).toContain('格式错误');
    wrapper.unmount();
  });
});
