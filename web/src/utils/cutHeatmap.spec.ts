import { describe, expect, it } from 'vitest';
import type { OpcHeatmap } from '@/api/types';
import { buildHeatmapOption, heatmapCells, heatmapHint, shortTime } from './cutHeatmap';

function data(overrides: Partial<OpcHeatmap> = {}): OpcHeatmap {
  return {
    face: 'f',
    side: 'left',
    bin_minutes: 5,
    start: '2026-11-10 08:00:00',
    end: '2026-11-10 08:10:00',
    n_supports: 2,
    times: ['2026-11-10 08:00:00', '2026-11-10 08:05:00', '2026-11-10 08:10:00'],
    values: [[3, null], [40, 45], [null, null]],
    minute_count: 11,
    coverage: 1,
    cuts: [{ cut_no: 7, cut_time: '2026-11-10 08:03:00', distance_m: 6, bin: 0 }],
    anchors: [{ at: '2026-11-10 08:03:00', from_cut: 7, to_cut: 20, bin: 0 }],
    ...overrides
  };
}

describe('cutHeatmap', () => {
  it('只输出非空格子 [时间片, 支架下标, 压力]', () => {
    expect(heatmapCells(data())).toEqual([[0, 0, 3], [1, 0, 40], [1, 1, 45]]);
  });

  it('提示：无数据 / 稀疏 / 正常', () => {
    expect(heatmapHint(null)).toBe('empty');
    expect(heatmapHint(data({ minute_count: 0, coverage: 0 }))).toBe('empty');
    expect(heatmapHint(data({ coverage: 0.1 }))).toBe('sparse');
    expect(heatmapHint(data())).toBe('');
  });

  it('支架号 1 在上，刀号实线与标定虚线挂在 markLine 上', () => {
    const option = buildHeatmapOption(data());
    expect(option.yAxis.inverse).toBe(true);
    expect(option.yAxis.data).toEqual(['1', '2']);
    expect(option.xAxis.data[0]).toBe('11-10 08:00');
    const lines = option.series[1].markLine.data;
    expect(lines.map((l: any) => l.name)).toEqual(['第 7 刀', '标定 7→20']);
    expect(lines[1].lineStyle.type).toBe('dashed');
    expect(option.visualMap.pieces.map((p: any) => p.gte)).toEqual([0, 5, 25, 38, 42, 48]);
  });

  it('shortTime 截成 月-日 时:分', () => {
    expect(shortTime('2026-11-10 08:05:00')).toBe('11-10 08:05');
  });
});
