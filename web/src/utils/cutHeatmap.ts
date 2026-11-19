import type { OpcHeatmap } from '@/api/types';

/**
 * 刀号标定辅助热力图的 ECharts 配置（纯函数，便于单测）。
 *
 * 横轴时间片、纵轴支架号（1 号在上），格子是时间片内最小压力。降柱移架的低压格
 * （白/蓝）沿工作面连成往返轨迹，往返一次是一刀；长时间红色是检修或停采。
 * 系统识别出的每一刀画实线“第 N 刀”，标定跳号画虚线“标定 M→N”。
 */

/** 固定色阶（MPa）：与现场压力云图一致 */
export const HEATMAP_PIECES = [
  { gte: 0, lt: 5, color: '#ffffff', label: '0–5 MPa' },
  { gte: 5, lt: 25, color: '#2f1fd6', label: '5–25 MPa' },
  { gte: 25, lt: 38, color: '#1ee01a', label: '25–38 MPa' },
  { gte: 38, lt: 42, color: '#f0e000', label: '38–42 MPa' },
  { gte: 42, lt: 48, color: '#e3141a', label: '42–48 MPa' },
  { gte: 48, lte: 100, color: '#8b0000', label: '≥48 MPa' }
];

/** 有数据的分钟占窗口比例低于该值时提示“分钟数据不足” */
export const SPARSE_COVERAGE = 0.3;

export type HeatmapHint = 'empty' | 'sparse' | '';

export function heatmapHint(data: OpcHeatmap | null): HeatmapHint {
  if (!data || data.minute_count === 0) return 'empty';
  if (data.coverage < SPARSE_COVERAGE) return 'sparse';
  return '';
}

/** "2026-11-10 08:05:00" → "11-10 08:05" */
export function shortTime(value: string): string {
  const match = String(value).match(/^\d{4}-(\d{2}-\d{2})[ T](\d{2}:\d{2})/);
  return match ? `${match[1]} ${match[2]}` : String(value);
}

/** 时间片起点加一个时间片的时长（分钟），如 08:05 + 5 → 08:10 */
export function addMinutesText(value: string, minutes: number): string {
  const date = new Date(value.replace(' ', 'T'));
  date.setMinutes(date.getMinutes() + minutes);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export interface HeatmapExtent {
  /** 首个有数据的时间片下标 */
  from: number;
  /** 最后一个有数据的时间片下标 */
  to: number;
}

/**
 * 横轴上有数据的时间片范围（任一支架有压力即算有数据）；整窗无数据返回 null。
 * 窗口取得比实际采集时间长时，首尾全空的时间片会让图面出现大片空白，
 * 操作员容易误以为系统出错，所以画图时只画这段。
 */
export function heatmapExtent(data: OpcHeatmap): HeatmapExtent | null {
  let from = -1;
  let to = -1;
  data.values.forEach((col, x) => {
    if (col.some((v) => v !== null && v !== undefined)) {
      if (from < 0) from = x;
      to = x;
    }
  });
  return from < 0 ? null : { from, to };
}

function cellsOf(values: Array<Array<number | null>>): Array<[number, number, number]> {
  const cells: Array<[number, number, number]> = [];
  values.forEach((col, x) => {
    col.forEach((v, y) => {
      if (v !== null && v !== undefined) cells.push([x, y, v]);
    });
  });
  return cells;
}

/** 稀疏的 [时间片, 支架下标, 压力] 三元组；null 格不画 */
export function heatmapCells(data: OpcHeatmap): Array<[number, number, number]> {
  return cellsOf(data.values);
}

export function buildHeatmapOption(data: OpcHeatmap): Record<string, any> {
  // 首尾没有压力的时间片不画（整窗无数据时保持原范围，交给“无数据”遮罩）
  const extent = heatmapExtent(data);
  const from = extent?.from ?? 0;
  const to = extent?.to ?? Math.max(0, data.times.length - 1);
  const times = data.times.slice(from, to + 1);
  const values = data.values.slice(from, to + 1);
  const supports = Array.from({ length: data.n_supports }, (_, i) => String(i + 1));
  const cutLines = data.cuts
    .filter((cut) => cut.bin >= from && cut.bin <= to)
    .map((cut) => ({
      xAxis: cut.bin - from,
      name: `第 ${cut.cut_no} 刀`,
      lineStyle: { color: 'rgba(0, 0, 0, 0.8)', width: 1, type: 'solid' },
      label: { formatter: `${cut.cut_no}`, color: '#e6f4ff', fontSize: 10 }
    }));
  const anchorLines = data.anchors
    .filter((item) => item.bin >= from && item.bin <= to)
    .map((item) => ({
      xAxis: item.bin - from,
      name: `标定 ${item.from_cut}→${item.to_cut}`,
      lineStyle: { color: '#ff9800', width: 2, type: 'dashed' },
      // 标定虚线常和该刀的竖线重合，标签放在线中部、加底色，避免和顶部刀号重叠
      label: {
        formatter: `标定 ${item.from_cut}→${item.to_cut}`, position: 'middle', color: '#ffb74d',
        fontSize: 11, backgroundColor: 'rgba(7, 15, 26, 0.85)', padding: [2, 4]
      }
    }));

  return {
    backgroundColor: 'transparent',
    animation: false,
    grid: { left: 44, right: 100, top: 30, bottom: 58 },
    tooltip: {
      trigger: 'item',
      formatter: (params: any) => {
        if (params?.componentType === 'markLine') return params.name ?? '';
        const [x, y, v] = params?.value ?? [];
        const time = times[x] ?? '';
        return `${time} 起 ${data.bin_minutes} 分钟<br>第 ${y + 1} 架：<b>${Number(v).toFixed(1)} MPa</b>（最小值）`;
      }
    },
    xAxis: {
      type: 'category',
      data: times.map(shortTime),
      axisLabel: { color: '#90caf9', fontSize: 10, hideOverlap: true },
      axisLine: { lineStyle: { color: '#3a6ea5' } },
      axisTick: { show: false },
      splitArea: { show: false }
    },
    yAxis: {
      type: 'category',
      data: supports,
      inverse: true,
      name: '支架号',
      nameLocation: 'middle',
      nameGap: 32,
      nameTextStyle: { color: '#90caf9', fontSize: 11 },
      axisLabel: { color: '#90caf9', fontSize: 10, interval: 9 },
      axisLine: { lineStyle: { color: '#3a6ea5' } },
      axisTick: { show: false }
    },
    visualMap: {
      type: 'piecewise',
      pieces: HEATMAP_PIECES,
      orient: 'vertical',
      right: 4,
      top: 'middle',
      itemWidth: 14,
      itemHeight: 12,
      // 不设 text：piecewise 设了 text 会隐藏每段的数值标签
      textStyle: { color: '#cfd8e6', fontSize: 10 },
      seriesIndex: 0
    },
    dataZoom: [
      { type: 'inside', xAxisIndex: 0 },
      {
        type: 'slider',
        xAxisIndex: 0,
        height: 16,
        bottom: 8,
        textStyle: { color: '#90caf9', fontSize: 10 },
        borderColor: '#2b6ea8'
      }
    ],
    series: [
      {
        name: '压力',
        type: 'heatmap',
        data: cellsOf(values),
        // 48 小时 × 221 架约 13 万格，一次画完约 200 ms；渐进渲染反而会半截停住
        progressive: 0,
        emphasis: { disabled: true }
      },
      {
        // 只用来挂刀号竖线与标定虚线，不画数据
        name: '刀号',
        type: 'line',
        data: [],
        silent: false,
        markLine: {
          symbol: ['none', 'none'],
          animation: false,
          // 支架号轴倒置（1 号在上），start 端在图顶，刀号不和时间轴标签打架
          label: { position: 'start' },
          data: [...cutLines, ...anchorLines]
        }
      }
    ]
  };
}
