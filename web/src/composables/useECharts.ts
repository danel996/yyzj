import echarts from '@/utils/echarts';
import type { EChartsType } from 'echarts/core';

export type ChartOption = Record<string, any>;

/**
 * ECharts 实例的生命周期封装（参考 mis-3d 的 composables/useECharts）：
 * - 首次 setOption 时延迟初始化，兼容未挂载/隐藏容器；
 * - ResizeObserver 跟随 flex 布局变化自动 resize；
 * - 组件卸载时 dispose，避免大屏长跑泄漏。
 */
export function useECharts<T extends HTMLElement>(elRef: Ref<T | undefined>) {
  let chart: EChartsType | null = null;
  let observer: ResizeObserver | null = null;
  let pending: ChartOption | null = null;

  function ensure() {
    if (!chart && elRef.value) chart = echarts.init(elRef.value);
    return chart;
  }

  function setOption(option: ChartOption, notMerge = true) {
    const instance = ensure();
    if (instance) instance.setOption(option, notMerge);
    else pending = option;
  }

  function clear() {
    chart?.clear();
  }

  function resize() {
    chart?.resize();
  }

  onMounted(() => {
    const el = elRef.value;
    if (!el) return;
    const instance = ensure();
    if (instance && pending) {
      instance.setOption(pending, true);
      pending = null;
    }
    observer = new ResizeObserver(() => chart?.resize());
    observer.observe(el);
  });

  onUnmounted(() => {
    observer?.disconnect();
    observer = null;
    chart?.dispose();
    chart = null;
  });

  return { setOption, clear, resize, getInstance: () => chart };
}
