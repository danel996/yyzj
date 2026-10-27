import { formatDateTime } from '@/utils/format';

/** 顶栏时钟：每秒刷新一次 */
export function useClock() {
  const now = ref(new Date());
  const text = computed(() => formatDateTime(now.value));
  let timer: number | undefined;

  onMounted(() => {
    now.value = new Date();
    timer = window.setInterval(() => (now.value = new Date()), 1000);
  });

  onUnmounted(() => {
    if (timer) window.clearInterval(timer);
  });

  return { now, text };
}
