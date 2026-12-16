// @vitest-environment jsdom
import { expect, it } from 'vitest';
import echarts from './echarts';
import { SVGRenderer } from 'echarts/renderers';
import { buildHeatmapOption } from './cutHeatmap';

it('压力图与图顶校正刻度能在实际 ECharts 中一起渲染', () => {
  echarts.use([SVGRenderer]);
  const chart = echarts.init(null, undefined, { renderer: 'svg', ssr: true, width: 1100, height: 420 });
  try {
    chart.setOption(buildHeatmapOption({ face: 'f', side: 'left', bin_minutes: 5,
      start: '2026-12-10 08:00:00', end: '2026-12-10 08:05:00', n_supports: 2,
      times: ['2026-12-10 08:00:00', '2026-12-10 08:05:00'],
      values: [[30, 35], [31, 34]], minute_count: 2, coverage: 1, cuts: [], anchors: [],
      corrections: [{time:'2026-12-10 08:00:00',count:800,bin:0}],
    }), true);
    expect(chart.renderToSVGString()).toContain('800');
  } finally { chart.dispose(); }
});
