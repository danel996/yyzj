import { describe, expect, it } from 'vitest';
import type { OpcHeatmap } from '@/api/types';
import {
  addMinutesText,
  buildHeatmapOption,
  durationText,
  heatmapCells,
  heatmapExtent,
  heatmapDisplayExtent,
  heatmapHint,
  interruptionRanges,
  rangesMinutes,
  shortTime,
  stalledRanges
} from './cutHeatmap';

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
  it('校正锚点在压力范围之外仍保留，悬停包含准确时间和累计数', () => {
    const d = data({
      values: [[null, null], [40, 45], [null, null]],
      corrections: [{ time: '2026-11-10 08:01:00', count: 800, bin: 0 },
                    { time: '2026-11-10 08:10:00', count: 810, bin: 2 }]
    });
    expect(heatmapExtent(d)).toEqual({ from: 1, to: 1 });
    expect(heatmapDisplayExtent(d)).toEqual({ from: 0, to: 2 });
    const option = buildHeatmapOption(d);
    const lines = option.series[3].data;
    expect(lines.map((line: any) => line.name)).toEqual(['校正累计 800 刀', '校正累计 810 刀']);
    expect(lines.map((line: any) => line.value)).toEqual([[0, 1], [2, 1]]);
    expect(option.series[3].symbolSize).toEqual([2, 8]);
    expect(option.series[3].symbolOffset).toEqual([0, -12]);
    expect(option.series[3].labelLayout.hideOverlap).toBe(true);
    expect(lines[0].label.formatter).toBe('800');
    expect(option.series[1].markLine.data.map((line: any) => line.name))
      .toEqual(['校正累计 800 刀', '校正累计 810 刀']);
    expect(option.series[1].markLine.data.every((line: any) => line.label.show === false)).toBe(true);
    expect(option.tooltip.formatter({ data: lines[0] }))
      .toBe('2026-11-10 08:01:00：累计 800 刀');
  });

  it('校正线替换范围内的旧识别线与跳号线，范围外的记录仍保留', () => {
    const option = buildHeatmapOption(data({
      times: ['2026-11-10 08:00:00', '2026-11-10 08:05:00', '2026-11-10 08:10:00',
        '2026-11-10 08:15:00', '2026-11-10 08:20:00'],
      values: Array.from({length: 5}, () => [40, 45]),
      correction_range: {start: '2026-11-10 08:05:00', end: '2026-11-10 08:15:00'},
      corrections: [{time:'2026-11-10 08:05:00',count:800,bin:1},
        {time:'2026-11-10 08:15:00',count:810,bin:3}],
      cuts: [0, 1, 2, 3, 4].map(i => ({cut_no: i + 1, cut_time: `2026-11-10 08:${String(i * 5).padStart(2, '0')}:00`, distance_m:i, bin:i})),
      anchors: [{at:'2026-11-10 08:10:00',from_cut:3,to_cut:4,bin:2}]
    }));
    const lines = option.series[1].markLine.data;
    expect(lines.map((line: any) => line.name)).toEqual(['第 1 刀', '第 5 刀', '校正累计 800 刀', '校正累计 810 刀']);
    expect(lines.map((line: any) => line.xAxis)).toEqual([0, 4, 1, 3]);
    expect(lines[2].lineStyle.width).toBe(1.5);
    expect(lines[2].label.show).toBe(false);
  });

  it('窗口落在两个校正点之间时，也不再显示这段的旧识别线', () => {
    const option = buildHeatmapOption(data({
      corrections: [], correction_range: {start:'2026-11-10 07:00:00',end:'2026-11-10 09:00:00'}
    }));
    expect(option.series[1].markLine.data).toEqual([]);
  });

  it('没有压力时也画校正点，同一时间片多个锚点合并标签但保留各自准确时间', () => {
    const option = buildHeatmapOption(data({
      values: [[null, null], [null, null], [null, null]], cuts: [], anchors: [],
      corrections: [{ time: '2026-11-10 08:05:00', count: 800, bin: 1 },
                    { time: '2026-11-10 08:06:00', count: 801, bin: 1 }]
    }));
    expect(option.xAxis.data).toEqual(['11-10 08:05']);
    const lines = option.series[3].data;
    expect(lines).toHaveLength(1);
    expect(lines[0].correctionTimes).toHaveLength(2);
    expect(lines[0].value[0]).toBe(0);
  });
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
    expect(option.yAxis[0].inverse).toBe(true);
    expect(option.yAxis[0].data).toEqual(['1', '2']);
    expect(option.xAxis.data[0]).toBe('11-10 08:00');
    const lines = option.series[1].markLine.data;
    expect(lines.map((l: any) => l.name)).toEqual(['第 7 刀', '标定 7→20']);
    expect(lines[1].lineStyle.type).toBe('dashed');
    expect(option.visualMap.pieces.map((p: any) => p.gte)).toEqual([0, 5, 25, 38, 42, 48]);
  });

  it('shortTime 截成 月-日 时:分', () => {
    expect(shortTime('2026-11-10 08:05:00')).toBe('11-10 08:05');
  });

  it('addMinutesText 加上时间片时长，跨小时 / 跨天会进位', () => {
    expect(addMinutesText('2026-11-10 08:05:00', 5)).toBe('2026-11-10 08:10');
    expect(addMinutesText('2026-11-10 23:58:00', 5)).toBe('2026-11-11 00:03');
  });

  it('extent 取首尾有压力的时间片，整窗空白返回 null', () => {
    expect(heatmapExtent(data())).toEqual({ from: 0, to: 1 });
    expect(heatmapExtent(data({ values: [[null, null], [null, null]] }))).toBeNull();
  });

  it('横轴裁掉首尾没有数据的时间片，刀号线跟着平移', () => {
    const option = buildHeatmapOption(data({
      times: [
        '2026-11-10 08:00:00', '2026-11-10 08:05:00', '2026-11-10 08:10:00',
        '2026-11-10 08:15:00', '2026-11-10 08:20:00'
      ],
      values: [[null, null], [null, null], [40, 45], [null, null], [30, null]],
      cuts: [
        { cut_no: 7, cut_time: '2026-11-10 08:00:00', distance_m: 6, bin: 0 },
        { cut_no: 8, cut_time: '2026-11-10 08:15:00', distance_m: 6, bin: 3 }
      ],
      anchors: [
        { at: '2026-11-10 08:10:00', from_cut: 7, to_cut: 20, bin: 2 },
        { at: '2026-11-10 08:20:00', from_cut: 20, to_cut: 21, bin: 4 }
      ]
    }));
    expect(option.xAxis.data).toEqual(['11-10 08:10', '11-10 08:15', '11-10 08:20']);
    expect(option.series[0].data).toEqual([[0, 0, 40], [0, 1, 45], [2, 0, 30]]);
    const lines = option.series[1].markLine.data;
    expect(lines.map((l: any) => l.name)).toEqual(['第 8 刀', '标定 7→20', '标定 20→21']);
    expect(lines.map((l: any) => l.xAxis)).toEqual([1, 0, 2]);
  });

  it('停机片不画 0–5 MPa 的白格，改成灰色底带', () => {
    const option = buildHeatmapOption(data({
      values: [[40, 45], [0.2, 0.4], [38, 39]],
      stalled: [1]
    }));
    // 中间那片所有读数都低于 5 MPa → 不画格子
    expect(option.series[0].data).toEqual([[0, 0, 40], [0, 1, 45], [2, 0, 38], [2, 1, 39]]);
    // 灰带用 custom 系列按整格画（markArea 在 category 轴上会差半格）
    expect(option.series[2].name).toBe('停机');
    expect(option.series[2].data).toEqual([[1, 1]]);
    // 相邻停机片合成一条，宽度按格数
    const merged = buildHeatmapOption(data({
      values: [[40, 45], [0.2, 0.4], [0.1, 0.3], [38, 39]],
      stalled: [1, 2]
    }));
    expect(merged.series[2].data).toEqual([[1, 2]]);
  });

  it('停机 / 未采集区间只保留横轴可见范围，并能折成时长', () => {
    const d = data({
      times: [
        '2026-11-10 08:00:00', '2026-11-10 08:05:00', '2026-11-10 08:10:00',
        '2026-11-10 08:15:00', '2026-11-10 08:20:00'
      ],
      values: [[40, 45], [null, null], [0.3, 0.2], [38, 39], [null, null]],
      stalled: [0, 2],
      interruptions: [{ from: 1, to: 1 }, { from: 4, to: 4 }]
    });
    // 可见范围 0–3：停机片 0 和 2 都在范围内
    expect(stalledRanges(d)).toEqual([{ from: 0, to: 0 }, { from: 2, to: 2 }]);
    // 第 4 片是尾部的空白，横轴已经裁掉，不再提示
    expect(interruptionRanges(d)).toEqual([{ from: 1, to: 1 }]);
    expect(rangesMinutes([{ from: 2, to: 3 }], 5)).toBe(10);
    expect(durationText(10)).toBe('约 10 分钟');
    expect(durationText(150)).toBe('约 2.5 小时');
    // heatmapCells 同样跳过停机片
    expect(heatmapCells(d)).not.toContainEqual([2, 0, 0.3]);
  });
});
