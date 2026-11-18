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
  const legendHandlers: ((selected: Record<string, boolean>) => void)[] = [];

  function ensure() {
    if (!chart && elRef.value) {
      chart = echarts.init(elRef.value);
      chart.on('legendselectchanged', (params: any) => {
        legendHandlers.forEach((handler) => handler(params?.selected ?? {}));
      });
    }
    return chart;
  }

  /** 订阅图例点击；实例延迟创建，所以先登记，init 时统一挂上 */
  function onLegendSelectChanged(handler: (selected: Record<string, boolean>) => void) {
    legendHandlers.push(handler);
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

  return { setOption, clear, resize, onLegendSelectChanged, getInstance: () => chart };
}
