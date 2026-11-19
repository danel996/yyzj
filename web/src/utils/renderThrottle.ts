/**
 * 重绘节流：同一时间窗内的多次触发合并成一次，保证“首次立即、之后至多每 intervalMs 一次，
 * 最后一次触发一定会执行”（trailing），所以界面不会停在过期数据上。
 *
 * 一次采集周期里 live、预测、算法状态会先后推送，且演示面采集周期最短 0.2 秒；
 * 每次都整图重绘既浪费 CPU，也让图例/悬浮提示状态被重置。
 */
export function createThrottle(fn: () => void, intervalMs: number, now: () => number = Date.now) {
  let last = -Infinity;
  let timer: ReturnType<typeof setTimeout> | null = null;

  function run() {
    timer = null;
    last = now();
    fn();
  }

  function schedule() {
    if (timer !== null) return;                 // 已有等待中的重绘，数据由它在执行时读取最新值
    const wait = last + intervalMs - now();
    if (wait <= 0) run();
    else timer = setTimeout(run, wait);
  }

  function cancel() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  return { schedule, cancel };
}

/**
 * 图表更新规划：结构（序列个数/名称、阈值、最优高亮等）不变时只合并数据，
 * 保留图例勾选、悬浮提示等交互状态；结构变化或被清空后整图重建。
 */
export class RenderPlanner {
  private last: string | null = null;

  /** 返回本次应整图重建（full）还是只更新数据（data） */
  next(structureKey: string): 'full' | 'data' {
    const same = this.last === structureKey;
    this.last = structureKey;
    return same ? 'data' : 'full';
  }

  /** 图表被 clear（无数据）后必须整图重建 */
  reset() {
    this.last = null;
  }
}
