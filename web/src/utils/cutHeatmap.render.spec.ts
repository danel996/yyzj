// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import * as echarts from 'echarts';
import type { OpcHeatmap } from '@/api/types';
import { buildHeatmapOption } from './cutHeatmap';

/**
 * 用 ECharts 自己把配置画成 SVG：确认“停机灰带”真的按整格落在对应时间片上。
 * 单看配置对象发现不了坐标问题（markArea 在 category 轴上按格中心取值，会左右各差半格，
 * 所以才改用 custom 矩形）；这里直接量最终图形。
 */
function renderSvg(data: OpcHeatmap): string {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const chart = echarts.init(el, null, { renderer: 'svg', width: 600, height: 300 });
  chart.setOption(buildHeatmapOption(data));
  const svg = chart.renderToSVGString();
  chart.dispose();
  el.remove();
  return svg;
}

function heatmap(overrides: Partial<OpcHeatmap> = {}): OpcHeatmap {
  return {
    face: 'f',
    side: 'left',
    bin_minutes: 5,
    start: '2026-11-21 08:00:00',
    end: '2026-11-21 08:25:00',
    n_supports: 3,
    times: [
      '2026-11-21 08:00:00', '2026-11-21 08:05:00', '2026-11-21 08:10:00',
      '2026-11-21 08:15:00', '2026-11-21 08:20:00'
    ],
    // 08:00 正常；08:05–08:10 停机（读数全 0）；08:15 未采集；08:20 正常
    values: [[40, 39, 38], [0, 0, 0], [0, 0, 0], [null, null, null], [42, 39, 40]],
    minute_count: 15,
    coverage: 1,
    low_mpa: 5,
    stalled: [1, 2],
    interruptions: [{ from: 3, to: 3 }],
    cuts: [{ cut_no: 1257, cut_time: '2026-11-21 08:20:00', distance_m: 6, bin: 4 }],
    anchors: [],
    ...overrides
  };
}

/** 停机灰带的矩形路径（ECharts 把 rgba 转成 rgb + fill-opacity） */
function greyBands(svg: string): Array<{ width: number; height: number; x: number; y: number }> {
  return [...svg.matchAll(
    /<path d="M([\d.]+) ([\d.]+)l([\d.]+) 0l0 ([\d.]+)l-[\d.]+ 0Z" fill="rgb\(150,160,178\)"/g
  )].map((m) => ({
    x: Number(m[1]), y: Number(m[2]), width: Number(m[3]), height: Number(m[4])
  }));
}

describe('buildHeatmapOption 渲染', () => {
  it('停机片画成灰色底带：两格宽、铺满支架高度，0–5 MPa 的白格不再出现在这一段', () => {
    const svg = renderSvg(heatmap());
    const bands = greyBands(svg);
    expect(bands).toHaveLength(1);
    // 绘图区宽 600-44-100=456，5 个时间片 → 每格 91.2 px；两格 ≈ 182 px
    expect(bands[0].width).toBeGreaterThan(175);
    expect(bands[0].width).toBeLessThan(190);
    // 高度铺满全部支架（绘图区 300-30-58=212 px）
    expect(bands[0].height).toBeGreaterThan(200);
    // 正常压力格与刀号竖线照旧（竖线标签只写刀号数字）
    expect(svg).toContain('fill="#f0e000"');          // 38–42 MPa
    expect(svg).toContain('1257');
  });

  it('没有停机片时不画灰带', () => {
    const svg = renderSvg(heatmap({
      values: [[0.5, 39, 38], [40, 39, 38], [1, 2, 38], [null, null, null], [38, 39, 40]],
      stalled: [],
      cuts: []
    }));
    expect(greyBands(svg)).toHaveLength(0);
    expect(svg).toContain('fill="#ffffff"');          // 0.5 / 1 / 2 MPa 仍是白色低压格
  });
});
