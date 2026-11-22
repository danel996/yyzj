import { describe, expect, it } from 'vitest';
import type { HydraulicCut, LiveReading, Prediction } from '@/api/types';
import {
  actualPanelSub,
  actualPanelTitle,
  currentCutDistance,
  currentCutNo,
  outputPanelSub,
  predictionPanelSub,
  predictionPanelTitle
} from './panelTitle';

function live(overrides: Partial<LiveReading> = {}): LiveReading {
  return { values: [30.1, 31.2], at: '2026-11-18 15:04:05', cut_no: 420, ...overrides };
}

function reading(overrides: Partial<HydraulicCut> = {}): HydraulicCut {
  return {
    cut_no: 405,
    distance_m: 350.3,
    cut_time: '2026-11-18 10:00:00',
    values: [30.0, 31.0],
    ...overrides
  };
}

function prediction(overrides: Partial<Prediction> = {}): Prediction {
  return {
    model_version: 'v0008',
    base_cut: 405,
    target_cut: 421,
    values: [32.0, 33.0],
    series: [],
    ...overrides
  };
}

describe('currentCutNo（当前刀 K）', () => {
  it('有 live 时取 live 的当前刀号（识别确认第 K 刀后 live.cut_no == K）', () => {
    expect(currentCutNo(live(), prediction(), reading())).toBe(420);
  });

  it('没有 live 时用预测目标倒推：标定后 K = target − 1', () => {
    expect(currentCutNo(null, prediction(), reading())).toBe(420);
  });

  it('没有 live 也没有预测时退回库内末刀', () => {
    expect(currentCutNo(null, null, reading())).toBe(405);
    expect(currentCutNo(null, null, null)).toBeNull();
  });

  it('正常流（未标定）下与库内末刀一致：target = 末刀 + 1', () => {
    const p = prediction({ base_cut: 405, target_cut: 406 });
    expect(currentCutNo(null, p, reading())).toBe(405);
  });
});

describe('实测面板标题与副标题', () => {
  it('有 live：标题「第 K 刀 · 推进 X m」，副标题「实时 · hh:mm:ss」', () => {
    const l = live({ distance_m: 363.3 });
    expect(actualPanelTitle(420, true, currentCutDistance(l, reading(), 420)))
      .toBe('第 420 刀 · 推进 363.3 m');
    expect(actualPanelSub(live(), reading(), 420, true)).toBe('实时 · 15:04:05');
  });

  it('没有 live：标题「第 K 刀」，副标题画第 K 刀落库那一帧', () => {
    const r = reading({ cut_no: 420, distance_m: 363.3, cut_time: '2026-11-18 14:00:00' });
    expect(actualPanelTitle(420, true, currentCutDistance(null, r, 420))).toBe('第 420 刀 · 推进 363.3 m');
    expect(actualPanelSub(null, r, 420, true)).toBe('落库 · 14:00:00');
  });

  it('跳号且没有数据（K > 库内末刀且没有 live）：标题带「暂无数据」，副标题注明显示的是第 M 刀', () => {
    expect(actualPanelTitle(420, false, currentCutDistance(null, reading(), 420))).toBe('第 420 刀 · 暂无数据');
    expect(currentCutDistance(null, reading(), 420)).toBeNull();   // 第 405 刀的距离不冒充第 420 刀
    expect(actualPanelTitle(420, true)).toBe('第 420 刀');           // 距离未知时只显示刀号
    expect(actualPanelSub(null, reading(), 420, false))
      .toBe('显示的是第 405 刀');
  });

  it('副标题不再出现「采集中」的提法', () => {
    const text = actualPanelSub(live(), reading(), 420, true);
    expect(text).not.toContain('采集中');
  });
});

describe('预测面板标题与副标题', () => {
  it('标题「第 K+1 刀」；副标题为基准刀，没有缺口时不提示', () => {
    const p = prediction({ target_cut: 406, base_cut: 405, gap_cuts: 0 });
    expect(predictionPanelTitle(p)).toBe('第 406 刀');
    expect(predictionPanelSub(p)).toBe('基准第 405 刀实测');
  });

  it('有目标刀推进距离时标题带距离', () => {
    const p = prediction({ target_cut: 406, target_distance_m: 351.19 });
    expect(predictionPanelTitle(p)).toBe('第 406 刀 · 推进 351.2 m');
  });

  it('gap_cuts > 0 时副标题加“跨缺口 N 刀，仅供参考”', () => {
    const p = prediction({ target_cut: 421, base_cut: 405, gap_cuts: 15 });
    expect(predictionPanelSub(p))
      .toBe('基准第 405 刀实测 · 跨缺口 15 刀，仅供参考');
  });

  it('没有预测时给出等待文案', () => {
    expect(predictionPanelTitle(undefined)).toBe('液压支架立柱压力');
    expect(predictionPanelSub(null)).toBe('等待下一刀预测…');
  });
});

describe('输出面板表头（当前刀实测 vs 下一刀预测）', () => {
  it('表头为「#K 实测 vs #K+1 预测（基准 #K）」', () => {
    expect(outputPanelSub(420, prediction({ target_cut: 421, base_cut: 420 })))
      .toBe('#420 实测 vs #421 预测（基准 #420）');
  });

  it('标定跨缺口时使用实际目标刀与基准刀', () => {
    expect(outputPanelSub(420, prediction({ target_cut: 431, base_cut: 420 })))
      .toBe('#420 实测 vs #431 预测（基准 #420）');
  });

  it('没有预测时给出等待文案', () => {
    expect(outputPanelSub(420, null)).toBe('等待下一刀预测…');
  });
});
