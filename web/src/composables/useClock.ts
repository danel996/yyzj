import { formatDateTime } from '@/utils/format';

/** 顶栏时钟：每秒刷新一次；可传入 OPC 时钟偏差（秒）显示校正后的时间。 */
export function useClock(offsetSeconds?: Ref<number>) {
  const now = ref(new Date());
  const text = computed(() => {
    const offset = offsetSeconds?.value ?? 0;
    return formatDateTime(new Date(now.value.getTime() + offset * 1000));
  });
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
