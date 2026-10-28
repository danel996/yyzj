<template>
  <ModulePanel :sub="subText">
    <template #title>
      {{ titleBase }} - <span class="mode-badge" :class="`mode-${mode}`">{{ modeText }}</span>
    </template>
    <template #stats>
      <StatBox :label="statsLabel.max" :value="`${fmt(stats.max, 1)} MPa`" />
      <StatBox label="超限" :value="`${stats.over} 个`" :level="stats.overLevel" />
      <StatBox :label="statsLabel.avg" :value="`${fmt(stats.avg, 1)} MPa`" />
    </template>

    <!-- 空态蒙层放在图表容器外层：ECharts 会独占容器子节点，Vue 不再管理其内部 DOM -->
    <div class="chart-wrap">
      <div ref="chartEl" class="module-chart"></div>
      <div v-if="!hasData" class="chart-empty">{{ emptyText }}</div>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import ModulePanel from '@/components/ModulePanel.vue';
import StatBox from '@/components/StatBox.vue';
import { HYDRAULIC } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { useECharts } from '@/composables/useECharts';
import { fmt, isValidPressure, levelByThreshold } from '@/utils/format';

/**
 * 液压支架工作压力面板。
 *
 * mode='actual'     → 实测曲线（实线）；
 * mode='prediction' → 下一刀预测曲线（虚线）。
 * 两块面板共用同一套坐标轴、刻度和阈值线，便于左右对照。
 */
const props = defineProps<{ mode: 'actual' | 'prediction' }>();

const store = useScreenStore();
const isActual = computed(() => props.mode === 'actual');
const titleBase = computed(() => (isActual.value ? '液压支架工作压力' : '液压支架工作压力'));
const modeText = computed(() => (isActual.value ? '实测' : '预测'));
const emptyText = computed(() => (isActual.value ? '等待实测数据…' : '等待预测数据…'));

const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const axisStyle = { color: '#90caf9', fontSize: 8 };
const isValid = (value: number | null | undefined) => isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

const values = computed<(number | null)[]>(() =>
  isActual.value ? (store.reading?.values ?? []) : (store.prediction?.values ?? [])
);

const hasData = computed(() => values.value.some((value) => isValid(value)));

const statsLabel = computed(() =>
  isActual.value ? { max: '最大压力', avg: '平均压力' } : { max: '最大预测', avg: '平均预测' }
);

const stats = computed(() => {
  const valid = values.value.filter((value): value is number => isValid(value));
  const max = valid.length ? Math.max(...valid) : null;
  const avg = valid.length ? valid.reduce((sum, value) => sum + value, 0) / valid.length : null;
  const over = valid.filter((value) => value >= store.warnMpa).length;
  const overLevel = valid.some((value) => value >= store.dangerMpa) ? 2 : over ? 1 : 0;
  return { max, avg, over, overLevel };
});

const subText = computed(() => {
  if (isActual.value) {
    const reading = store.reading;
    if (!reading) return '等待服务端数据…';
    return `${store.nSupports} 个支架 / 第 ${reading.cut_no} 刀 ${Number(reading.distance_m).toFixed(1)} m / ${reading.cut_time || ''}`;
  }
  const prediction = store.prediction;
  if (!prediction) return '等待服务端预测…';
  const distance = prediction.target_distance_m === undefined || prediction.target_distance_m === null
    ? ''
    : ` ${Number(prediction.target_distance_m).toFixed(1)} m`;
  return `${store.nSupports} 个支架 / 预测第 ${prediction.target_cut} 刀${distance} / 基于第 ${prediction.base_cut} 刀`;
});

/** 每隔 10 个支架显示一个刻度，并强制保留首、尾支架；末段过近时跳过前一个标签 */
function labelIndexes(count: number): Set<number> {
  const out = new Set<number>();
  for (let i = 0; i < count; i += 10) out.add(i);
  if (count > 0) out.add(count - 1);
  const sorted = [...out].sort((a, b) => a - b);
  for (let i = sorted.length - 1; i > 0; i -= 1) {
    if (sorted[i] - sorted[i - 1] < 3) out.delete(sorted[i - 1]);
  }
  return out;
}

function renderLine() {
  const source = values.value;
  if (!source.length || !hasData.value) {
    chart.clear();
    return;
  }
  const xs = source.map((_, index) => `#${index + 1}`);
  const data = source.map((value) => (isValid(value) ? value : null));
  const maxIdx = data.reduce<number>((acc, value, index) => (value !== null && (acc < 0 || value > (data[acc] as number)) ? index : acc), -1);
  const ticks = labelIndexes(source.length);

  const baseSeries = {
    name: isActual.value ? '实测' : '预测',
    type: 'line' as const,
    symbol: 'none',
    connectNulls: false,
    data,
    lineStyle: isActual.value
      ? { width: 1.6 }
      : { width: 1.6, type: 'dashed' as const, color: '#e1bee7' },
    itemStyle: isActual.value ? undefined : { color: '#e1bee7' },
    areaStyle: isActual.value
      ? {
        color: {
          type: 'linear' as const,
          x: 0,
          y: 0,
          x2: 0,
          y2: 1,
          colorStops: [
            { offset: 0, color: 'rgba(79,195,247,0.25)' },
            { offset: 1, color: 'rgba(79,195,247,0.02)' }
          ]
        }
      }
      : undefined,
    markPoint:
      maxIdx < 0
        ? undefined
        : {
          symbolSize: 34,
          label: { fontSize: 9, color: '#fff' },
          data: [{ coord: [maxIdx, data[maxIdx]], value: (data[maxIdx] as number).toFixed(1), name: '最大' }]
        },
    markLine: {
      silent: true,
      symbol: 'none',
      lineStyle: { type: 'dashed' as const },
      label: { fontSize: 9 },
      data: [
        {
          name: '预警',
          yAxis: store.warnMpa,
          lineStyle: { color: '#ff9100' },
          label: {
            color: '#ff9100',
            position: 'insideEndBottom',
            padding: [1, 3],
            formatter: `预警 ${store.warnMpa}`
          }
        },
        {
          name: '危险',
          yAxis: store.dangerMpa,
          lineStyle: { color: '#ff1744' },
          label: {
            color: '#ff1744',
            position: 'insideEndTop',
            padding: [1, 3],
            formatter: `危险 ${store.dangerMpa}`
          }
        }
      ]
    }
  };

  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 38, right: 16, top: 30, bottom: 30 },
    tooltip: {
      trigger: 'axis',
      formatter: (params: any[]) => {
        const item = params[0];
        const text = item?.value === null || item?.value === undefined ? '无效' : `${Number(item.value).toFixed(1)} MPa`;
        return `支架 ${item?.axisValue}<br>${item?.marker ?? ''}${item?.seriesName ?? ''}: <b>${text}</b>`;
      }
    },
    visualMap: isActual.value
      ? {
        show: false,
        seriesIndex: 0,
        dimension: 1,
        pieces: [
          { max: store.warnMpa, color: '#00e676' },
          { min: store.warnMpa, max: store.dangerMpa, color: '#ff9100' },
          { min: store.dangerMpa, color: '#ff1744' }
        ]
      }
      : undefined,
    xAxis: {
      type: 'category',
      name: '支架号',
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      data: xs,
      // 每 5 个支架一个刻度，首尾强制显示；避免 172 个标签挤成一团
      axisLabel: {
        ...axisStyle,
        fontSize: 9,
        interval: (index: number) => ticks.has(index),
        showMinLabel: true,
        showMaxLabel: true,
        margin: 8,
        formatter: (value: string) => value.replace('#', '')
      },
      axisTick: { interval: (index: number) => ticks.has(index), length: 4 },
      axisLine: { lineStyle: { color: '#3a6ea5' } }
    },
    yAxis: {
      type: 'value',
      name: 'MPa',
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      nameGap: 6,
      min: 10,
      max: 50,
      axisLabel: { color: '#90caf9', fontSize: 9 },
      axisLine: { show: true, lineStyle: { color: '#3a6ea5', width: 1 } },
      splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
    },
    series: [baseSeries]
  });
}

function render() {
  if (!hasData.value) {
    chart.clear();
    return;
  }
  renderLine();
}

watch(
  () => [smoke(), store.warnMpa, store.dangerMpa],
  () => render()
);

/** 仅用于让 watch 依赖到当前面板的数据源，避免把整个 store 作为依赖 */
function smoke() {
  return isActual.value ? store.reading : store.prediction;
}

onMounted(() => render());
</script>

<style scoped>
.chart-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
}

.chart-wrap .module-chart {
  width: 100%;
}
</style>
