import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RenderPlanner, createThrottle } from './renderThrottle';

describe('createThrottle', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('首次立即执行，窗口内的多次触发合并为最后一次', () => {
    const fn = vi.fn();
    const throttle = createThrottle(fn, 250, () => Date.now());
    throttle.schedule();
    expect(fn).toHaveBeenCalledTimes(1);
    throttle.schedule();
    throttle.schedule();
    throttle.schedule();
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(249);
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1);
    expect(fn).toHaveBeenCalledTimes(2);          // 合并后补一次，保证界面不停在过期数据上
    vi.advanceTimersByTime(1000);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it('间隔足够长后再次触发立即执行', () => {
    const fn = vi.fn();
    const throttle = createThrottle(fn, 250, () => Date.now());
    throttle.schedule();
    vi.advanceTimersByTime(300);
    throttle.schedule();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it('cancel 取消等待中的重绘（组件卸载时用）', () => {
    const fn = vi.fn();
    const throttle = createThrottle(fn, 250, () => Date.now());
    throttle.schedule();
    throttle.schedule();
    throttle.cancel();
    vi.advanceTimersByTime(1000);
    expect(fn).toHaveBeenCalledTimes(1);
  });
});

describe('RenderPlanner', () => {
  it('结构不变只更新数据，结构变化或清空后整图重建', () => {
    const planner = new RenderPlanner();
    expect(planner.next('a')).toBe('full');
    expect(planner.next('a')).toBe('data');
    expect(planner.next('a')).toBe('data');
    expect(planner.next('b')).toBe('full');
    planner.reset();
    expect(planner.next('b')).toBe('full');
  });
});
