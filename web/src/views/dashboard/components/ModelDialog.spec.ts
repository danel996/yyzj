// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import type { ModelVersion } from '@/api/types';

function version(v: string, algorithm: string, status: ModelVersion['status'] = 'archived'): ModelVersion {
  return {
    version: v, algorithm, status, mode: 'full', created_at: '2026-11-19 10:00:00',
    train_from_cut: 1, train_to_cut: 400, includes_sim: false, metrics: { holdout_mae: 2.5 }
  };
}

const state = vi.hoisted(() => ({ items: [] as ModelVersion[] }));
const api = vi.hoisted(() => ({
  fetchModels: vi.fn(async () => ({ active: null, items: state.items })),
  fetchTrainRequests: vi.fn(async () => []),
  activateModel: vi.fn(async () => ({})),
  requestTrain: vi.fn(async () => ({ id: 1, status: 'queued' })),
  putSettings: vi.fn(async (patch: Record<string, unknown>) => patch)
}));
vi.mock('@/api', () => api);

const confirm = vi.hoisted(() => vi.fn(async () => 'confirm'));
vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<typeof import('element-plus')>();
  return { ...actual, ElMessageBox: { ...actual.ElMessageBox, confirm } };
});

import ModelDialog from './ModelDialog.vue';
import { useScreenStore } from '@/store/modules/screen';

/** 模型管理对话框：四个算法的版本不能混在一起，上线必须明确是哪个算法。 */
describe('ModelDialog 版本列表', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    setActivePinia(createPinia());
    api.activateModel.mockClear();
    api.requestTrain.mockClear();
    api.putSettings.mockClear();
    confirm.mockClear();
    state.items = [
      version('v0006', 'PINN', 'active'),
      version('v0005', 'LightGBM', 'candidate'),
      version('v0004', 'LightGBM', 'active'),
      version('v0003', 'RF_LSTM', 'archived'),
      version('v0002', 'RF_LSTM', 'active')
    ];
  });

  async function openDialog() {
    const wrapper = mount(ModelDialog, { attachTo: document.body });
    (wrapper.vm as unknown as { open: () => void }).open();
    await flushPromises();
    await flushPromises();
    return wrapper;
  }

  const rows = () => Array.from(document.querySelectorAll('.model-table .el-table__body tbody tr'));
  const clickFilter = async (label: string) => {
    const button = Array.from(document.querySelectorAll('.version-filter .el-radio-button__inner'))
      .find((el) => el.textContent?.trim() === label) as HTMLElement | undefined;
    expect(button, `筛选按钮 ${label}`).toBeTruthy();
    button!.click();
    await flushPromises();
  };

  it('列表带“算法”列，并提供按算法筛选', async () => {
    const wrapper = await openDialog();
    expect(rows()).toHaveLength(5);
    const header = Array.from(document.querySelectorAll('.model-table th')).map((el) => el.textContent?.trim());
    expect(header).toContain('算法');
    const filters = Array.from(document.querySelectorAll('.version-filter .el-radio-button__inner'))
      .map((el) => el.textContent?.trim());
    expect(filters).toEqual(['全部', 'RF–LSTM', 'LightGBM', 'PINN']);      // 固定顺序，PINN 最后

    await clickFilter('LightGBM');
    expect(rows()).toHaveLength(2);
    expect(rows().every((row) => row.textContent?.includes('LightGBM'))).toBe(true);
    wrapper.unmount();
  });

  it('上线确认写明算法与被替换的在线版本，并只上线所点的版本', async () => {
    const wrapper = await openDialog();
    await clickFilter('LightGBM');
    const button = Array.from(document.querySelectorAll('.model-table .el-button'))
      .find((el) => el.textContent?.trim() === '上线') as HTMLElement | undefined;
    expect(button, 'candidate 行应有“上线”按钮').toBeTruthy();
    button!.click();
    await flushPromises();
    await flushPromises();

    expect(confirm).toHaveBeenCalledTimes(1);
    const text = String((confirm.mock.calls[0] as unknown[])[0]);
    expect(text).toContain('LightGBM v0005');
    expect(text).toContain('当前在线的 LightGBM v0004');
    expect(text).not.toContain('v0006');                                  // 不会拿别的算法的在线版本比较
    expect(api.activateModel).toHaveBeenCalledWith('v0005');
    wrapper.unmount();
  });

  it('训练门槛按相对百分比展示：默认 120% / 110%', async () => {
    const wrapper = await openDialog();
    const rows = Array.from(document.querySelectorAll('.model-dialog .dialog-row'));
    const row = rows.find((el) => el.textContent?.includes('挑战者 MAE ≤'));
    const values = Array.from(row!.querySelectorAll('input')).map((el) => (el as HTMLInputElement).value);
    expect(values).toEqual(['120', '110']);
    wrapper.unmount();
  });

  it('保存设置时提交训练门槛比例', async () => {
    const wrapper = await openDialog();
    const save = () => Array.from(document.querySelectorAll('.model-dialog .el-button'))
      .find((el) => el.textContent?.trim() === '保存设置') as HTMLElement;
    save().click();
    await flushPromises();
    expect(api.putSettings).toHaveBeenCalledWith(expect.objectContaining({
      promote_tolerance: 0.2,
      baseline_margin: -0.1
    }));
    wrapper.unmount();
  });

  it('训练按钮作用于筛选的算法；选“全部”时训练全部启用算法', async () => {
    const store = useScreenStore();
    store.selectedAlgorithms = ['PB_HGB'];
    const wrapper = await openDialog();
    const train = () => Array.from(document.querySelectorAll('.model-dialog .el-button'))
      .find((el) => el.textContent?.trim() === '立即增量训练') as HTMLElement;

    train().click();
    await flushPromises();
    expect(api.requestTrain).toHaveBeenLastCalledWith('finetune', undefined);

    await clickFilter('PINN');
    train().click();
    await flushPromises();
    expect(api.requestTrain).toHaveBeenLastCalledWith('finetune', 'PINN');
    wrapper.unmount();
  });

  it('超过一页时分页', async () => {
    state.items = Array.from({ length: 45 }, (_, i) =>
      version(`v${String(i + 1).padStart(4, '0')}`, 'RF_LSTM', i === 44 ? 'active' : 'archived'));
    const wrapper = await openDialog();
    expect(rows()).toHaveLength(20);
    expect(document.querySelector('.model-pager')).toBeTruthy();
    wrapper.unmount();
  });
});
