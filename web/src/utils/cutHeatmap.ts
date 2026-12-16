import type { OpcHeatmap } from '@/api/types';

/**
 * 横轴时间片、纵轴支架号（1 号在上），格子是时间片内最小压力。降柱移架的低压格
 * （白/蓝）沿工作面连成往返轨迹，往返一次是一刀；长时间红色是检修或停采。
 * 整面压力都低于 low_mpa 的时间片（现场停机、网关给 0）不画成 0–5 MPa 的白格，
 * 改画成灰色底带“停机/无有效读数”，否则几小时的白墙看起来像渲染故障、还会被
 * 误读成一刀。系统识别出的每一刀画实线“第 N 刀”，标定跳号画虚线“标定 M→N”。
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

export interface HeatmapRange {
  /** 起始时间片下标（闭区间） */
  from: number;
  /** 结束时间片下标（闭区间） */
  to: number;
}

/** 停机/无有效读数时画的灰带颜色 */
export const STALLED_COLOR = 'rgba(150, 160, 178, 0.32)';
/** 后端未给 low_mpa 时的兜底（与 clean.min_valid_mpa 默认值一致） */
export const DEFAULT_LOW_MPA = 5;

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

/** 图面范围包含校正锚点，避免首尾缺少压力数据时把人工校正标记裁掉。 */
export function heatmapDisplayExtent(data: OpcHeatmap): HeatmapExtent | null {
  const pressure = heatmapExtent(data);
  const bins = (data.corrections ?? []).map(item => item.bin)
    .filter(bin => Number.isInteger(bin) && bin >= 0 && bin < data.times.length);
  if (pressure) bins.push(pressure.from, pressure.to);
  return bins.length ? { from: Math.min(...bins), to: Math.max(...bins) } : null;
}

/** 整片压力都低于 low_mpa 的时间片：停机/无有效读数，不能当成 0–5 MPa 的低压轨迹 */
export function heatmapStalled(data: OpcHeatmap): number[] {
  return Array.isArray(data.stalled) ? data.stalled : [];
}

export function lowMpa(data: OpcHeatmap): number {
  return Number(data.low_mpa ?? DEFAULT_LOW_MPA);
}

function toRanges(indexes: number[]): HeatmapRange[] {
  const out: HeatmapRange[] = [];
  [...indexes].sort((a, b) => a - b).forEach((i) => {
    const last = out[out.length - 1];
    if (last && i <= last.to + 1) last.to = Math.max(last.to, i);
    else out.push({ from: i, to: i });
  });
  return out;
}

function clipRanges(ranges: HeatmapRange[], extent: HeatmapExtent | null): HeatmapRange[] {
  if (!extent) return ranges;
  return ranges
    .map((r) => ({ from: Math.max(r.from, extent.from), to: Math.min(r.to, extent.to) }))
    .filter((r) => r.to >= r.from);
}

/** 停机/无有效读数的连续区间，只保留横轴可见范围 */
export function stalledRanges(data: OpcHeatmap): HeatmapRange[] {
  return clipRanges(toRanges(heatmapStalled(data)), heatmapDisplayExtent(data));
}

/** 未采集（整片没有任何读数）的连续区间，只保留横轴可见范围 */
export function interruptionRanges(data: OpcHeatmap): HeatmapRange[] {
  const list = Array.isArray(data.interruptions) ? data.interruptions : [];
  return clipRanges(toRanges(list.flatMap((r) => rangeIndexes(r.from, r.to))),
    heatmapDisplayExtent(data));
}

function rangeIndexes(from: number, to: number): number[] {
  const out: number[] = [];
  for (let i = from; i <= to; i += 1) out.push(i);
  return out;
}

/** 区间合计时长文案：`约 35 分钟` / `约 4.5 小时` */
export function durationText(minutes: number): string {
  const value = Math.max(0, Number(minutes) || 0);
  if (value < 60) return `约 ${Math.round(value)} 分钟`;
  return `约 ${(value / 60).toFixed(1)} 小时`;
}

/** 区间合计分钟数（按时间片个数 × 每片分钟） */
export function rangesMinutes(ranges: HeatmapRange[], binMinutes: number): number {
  return ranges.reduce((sum, r) => sum + (r.to - r.from + 1), 0) * Number(binMinutes || 0);
}

function cellsOf(values: Array<Array<number | null>>, offset = 0,
                 skip?: (index: number) => boolean): Array<[number, number, number]> {
  const cells: Array<[number, number, number]> = [];
  values.forEach((col, x) => {
    const index = offset + x;
    if (skip?.(index)) return;
    col.forEach((v, y) => {
      if (v !== null && v !== undefined) cells.push([x, y, v]);
    });
  });
  return cells;
}

/** 稀疏的 [时间片, 支架下标, 压力] 三元组；null 格与停机片不画 */
export function heatmapCells(data: OpcHeatmap): Array<[number, number, number]> {
  const stalled = new Set(heatmapStalled(data));
  return cellsOf(data.values, 0, (index) => stalled.has(index));
}

export function buildHeatmapOption(data: OpcHeatmap): Record<string, any> {
  // 首尾没有压力的时间片不画（整窗无数据时保持原范围，交给“无数据”遮罩）
  const extent = heatmapDisplayExtent(data);
  const from = extent?.from ?? 0;
  const to = extent?.to ?? Math.max(0, data.times.length - 1);
  const times = data.times.slice(from, to + 1);
  const values = data.values.slice(from, to + 1);
  const stalled = new Set(heatmapStalled(data));
  // 停机底带按裁剪后的下标给（custom 系列按整格画矩形）
  const stallBands = stalledRanges(data).map((range) => [range.from - from, range.to - from]);
  const supports = Array.from({ length: data.n_supports }, (_, i) => String(i + 1));
  const correctionTimes = (data.corrections ?? []).map(item => item.time).sort();
  const correctionRange = data.correction_range ?? (correctionTimes.length
    ? { start: correctionTimes[0], end: correctionTimes[correctionTimes.length - 1] } : null);
  const correctionBins = new Set((data.corrections ?? []).map(item => item.bin));
  const replacedByCorrection = (time: string | null, bin: number) => {
    const stamp = time?.replace('T', ' ').slice(0, 19);
    return correctionBins.has(bin) || Boolean(stamp && correctionRange
      && stamp >= correctionRange.start && stamp <= correctionRange.end);
  };
  const cutLines = data.cuts
    .filter((cut) => cut.bin >= from && cut.bin <= to && !replacedByCorrection(cut.cut_time, cut.bin))
    .map((cut) => ({
      xAxis: cut.bin - from,
      name: `第 ${cut.cut_no} 刀`,
      lineStyle: { color: 'rgba(0, 0, 0, 0.8)', width: 1, type: 'solid' },
      label: { formatter: `${cut.cut_no}`, color: '#e6f4ff', fontSize: 10 }
    }));
  const anchorLines = data.anchors
    .filter((item) => item.bin >= from && item.bin <= to && !replacedByCorrection(item.at, item.bin))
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
  // 多个校正点落在同一时间片时合并标签，精确时间全部保留在悬停提示中。
  const correctionGroups = new Map<number, NonNullable<OpcHeatmap['corrections']>>();
  for (const item of data.corrections ?? []) {
    if (item.bin < from || item.bin > to) continue;
    const group = correctionGroups.get(item.bin) ?? [];
    group.push(item);
    correctionGroups.set(item.bin, group);
  }
  const correctionTicks = [...correctionGroups].map(([bin, items]) => {
    const counts = items.map(item => item.count);
    const label = counts.length === 1 ? `${counts[0]}` : `${counts[0]}…${counts[counts.length - 1]}`;
    return {
      value: [bin - from, 1],
      name: `校正累计 ${label} 刀`,
      correctionTimes: items.map(item => `${item.time}：累计 ${item.count} 刀`),
      label: { formatter: label }
    };
  });
  const correctionLines = correctionTicks.map(tick => ({
    xAxis: tick.value[0], name: tick.name, correctionTimes: tick.correctionTimes,
    lineStyle: { color: '#000000', width: 1.5, type: 'solid', opacity: 1 },
    // 只保留图顶刀号，压力区域内不放文字底框。
    label: { show: false }
  }));

  return {
    backgroundColor: 'transparent',
    animation: false,
    grid: { left: 44, right: 100, top: correctionTicks.length ? 52 : 30, bottom: 58 },
    graphic: correctionTicks.length ? [{
      type: 'text', left: 6, top: 17,
      style: { text: '校正', fill: '#80f7ff', font: 'bold 11px sans-serif' }, silent: true
    }] : [],
    tooltip: {
      trigger: 'item',
      formatter: (params: any) => {
        if (params.data?.correctionTimes) return params.data.correctionTimes.join('<br>');
        if (params?.componentType === 'markLine') {
          return params.name ?? '';
        }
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
    yAxis: [{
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
    }, {
      // 校正刻度固定在图顶，独立于支架数量；仅作为定位轴，不显示刻度。
      type: 'value', min: 0, max: 1, show: false,
      axisPointer: { show: false }
    }],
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
        // 停机片不画格子（交给下面的灰色底带），其余按时间片内最小值
        data: cellsOf(values, from, (index) => stalled.has(index)),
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
          data: [...cutLines, ...anchorLines, ...correctionLines]
        }
      },
      {
        // 停机/无有效读数时段：灰色底带。用 custom 矩形而不是 markArea：
        // category 轴上 markArea 按“格中心”取坐标，画出来会左右各差半格。
        name: '停机',
        type: 'custom',
        silent: true,
        z: 1,
        data: stallBands,
        renderItem: (params: any, api: any) => {
          const start = Number(api.value(0));
          const end = Number(api.value(1));
          const bandWidth = api.size([1, 0])[0];
          const bandHeight = api.size([0, 1])[1];
          const topLeft = api.coord([start, 0]);
          const bottom = api.coord([end, supports.length - 1]);
          return {
            type: 'rect',
            shape: {
              x: topLeft[0] - bandWidth / 2,
              y: topLeft[1] - bandHeight / 2,
              width: bandWidth * (end - start + 1),
              height: bottom[1] - topLeft[1] + bandHeight
            },
            style: { fill: STALLED_COLOR }
          };
        }
      },
      {
        name: '刀数校正',
        type: 'scatter',
        yAxisIndex: 1,
        data: correctionTicks,
        // 在压力图上方单独留一行，细刻度与刀号不覆盖压力格子。
        clip: false,
        symbol: 'rect', symbolSize: [2, 8], symbolOffset: [0, -12],
        itemStyle: { color: '#80f7ff', opacity: 1 },
        label: { show: true, position: 'top', distance: 5, color: '#c2fcff', fontSize: 11,
          fontWeight: 'bold', textBorderColor: '#081421', textBorderWidth: 2 },
        labelLayout: { hideOverlap: true },
        emphasis: { scale: 1.5, itemStyle: { color: '#ffffff', opacity: 1 } },
        z: 8
      }
    ]
  };
}
