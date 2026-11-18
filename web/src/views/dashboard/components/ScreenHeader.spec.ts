// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter } from 'vue-router';

vi.mock('@/api', () => ({
  setMaintenance: vi.fn(async () => ({})),
  fetchCutAnchor: vi.fn(async () => ({})),
  setCutAnchor: vi.fn(async () => ({})),
  fetchOpcDecisions: vi.fn(async () => ({ items: [] })),
  fetchOpcMinutes: vi.fn(async () => ({ items: [] }))
}));

import ScreenHeader from './ScreenHeader.vue';

/** 顶栏“设置”下拉菜单（T18）：各项打开正确的抽屉或对话框；顶栏不再有“待处理 N”按钮。 */
describe('ScreenHeader 设置下拉菜单', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  function mountHeader() {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/faces/:faceId', component: { template: '<div />' } }
      ]
    });
    return mount(ScreenHeader, {
      attachTo: document.body,
      global: {
        plugins: [router],
        // 刀号标定对话框单独测试；这里只验证打开动作
        stubs: { CutAnchorDialog: true }
      }
    });
  }

  it('点击“设置”展开菜单，包含「数据审核」「模型管理」「刀号标定」三项', async () => {
    const wrapper = mountHeader();
    await flushPromises();
    await wrapper.find('.settings-btn').trigger('click');
    // el-dropdown 的弹出层挂在 body 下，等 popper 渲染完成
    await flushPromises();
    const items = Array.from(document.querySelectorAll('.el-dropdown-menu__item'))
      .map((item) => item.textContent?.trim());
    expect(items).toEqual(['数据审核', '模型管理', '刀号标定']);
    wrapper.unmount();
  });

  it('菜单命令 review → 触发 open-review（打开审核抽屉）；顶栏不显示待处理数量', async () => {
    const wrapper = mountHeader();
    await flushPromises();
    // 原顶栏“待处理 N”按钮已移入设置菜单
    expect(wrapper.find('.review-btn').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('待处理');

    const dropdown = wrapper.findComponent({ name: 'ElDropdown' });
    dropdown.vm.$emit('command', 'review');
    await flushPromises();
    expect(wrapper.emitted('open-review')).toHaveLength(1);
    wrapper.unmount();
  });

  it('菜单命令 model → 触发 open-settings（打开模型管理对话框）', async () => {
    const wrapper = mountHeader();
    await flushPromises();
    const dropdown = wrapper.findComponent({ name: 'ElDropdown' });
    expect(dropdown.exists()).toBe(true);
    dropdown.vm.$emit('command', 'model');
    await flushPromises();
    expect(wrapper.emitted('open-settings')).toHaveLength(1);
    wrapper.unmount();
  });

  it('菜单命令 anchor → 打开刀号标定对话框（不再有独立的“刀号”按钮）', async () => {
    const wrapper = mountHeader();
    await flushPromises();
    // 原顶栏“刀号”按钮已删除
    expect(wrapper.find('.anchor-btn').exists()).toBe(false);

    const dropdown = wrapper.findComponent({ name: 'ElDropdown' });
    dropdown.vm.$emit('command', 'anchor');
    await flushPromises();
    const dialog = wrapper.findComponent({ name: 'CutAnchorDialog' });
    expect(dialog.exists()).toBe(true);
    expect(dialog.props('modelValue')).toBe(true);
    wrapper.unmount();
  });
});
