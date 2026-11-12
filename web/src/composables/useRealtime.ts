import { useScreenStore } from '@/store/modules/screen';

/**
 * 大屏实时通道的生命周期封装：
 * 页面挂载即连接 /ws/realtime，卸载断开（组件内不需要关心重连细节）。
 */
export function useRealtime() {
  const store = useScreenStore();

  onMounted(() => void store.init());
  onUnmounted(() => store.disconnect());

  return store;
}
