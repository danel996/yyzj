<template>
  <ModulePanel title="液压支架支撑压力" :sub="subText">
    <template #stats>
      <StatBox label="最大压力" :value="`${fmt(stats.max, 1)} MPa`" />
      <StatBox label="超限" :value="`${stats.over} 个`" :level="stats.overLevel" />
      <StatBox label="平均压力" :value="`${fmt(stats.avg, 1)} MPa`" />
      <StatBox :label="predLabel" :value="`${fmt(stats.predMax, 1)} MPa`" :level="stats.predLevel" />
    </template>

    <!-- 空态蒙层放在图表容器外层：ECharts 会独占容器子节点，Vue 不再管理其内部 DOM -->
    <div class="chart-wrap">
      <div ref="chartEl" class="module-chart"></div>
      <div v-if="!store.reading" class="chart-empty">等待服务端数据…</div>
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
 * 液压支架支撑压力：数据全部来自服务端推送（store.reading / prediction），
 * 展示「实测 + 下一刀预测」曲线。
 */
const store = useScreenStore();

const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const axisStyle = { color: '#90caf9', fontSize: 8 };

const isValid = (value: number | null | undefined) => isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

const stats = computed(() => {
  const reading = store.reading;
  const prediction = store.prediction;
  if (!reading) {
    return { max: null as number | null, avg: null as number | null, over: 0, overLevel: 0, predMax: null as number | null, predLevel: 0 };
  }
  const values = reading.values.filter((value): value is number => isValid(value));
  const max = values.length ? Math.max(...values) : null;
  const avg = values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
  const over = values.filter((value) => value >= store.warnMpa).length;
  const overLevel = values.some((value) => value >= store.dangerMpa) ? 2 : over ? 1 : 0;
  const predValues = (prediction?.values ?? []).filter((value): value is number => value !== null && value !== undefined);
  const predMax = predValues.length ? Math.max(...predValues) : null;
  const predLevel = predMax === null ? 0 : levelByThreshold(predMax, store.warnMpa, store.dangerMpa);
  return { max, avg, over, overLevel, predMax, predLevel };
});

const subText = computed(() => {
  const reading = store.reading;
  if (!reading) return '等待服务端数据…';
  const distance = Number(reading.distance_m).toFixed(1);
  return `${store.nSupports} 个支架 / 第 ${reading.cut_no} 刀 ${distance} m / ${reading.cut_time || ''}`;
});

const predLabel = computed(() => (store.prediction ? `第 ${store.prediction.target_cut} 刀预测最大` : '下一刀预测最大'));

function renderLine() {
  const reading = store.reading;
  if (!reading) return;
  const prediction = store.prediction;
  const xs = reading.values.map((_, i) => `#${i + 1}`);
  const real = reading.values.map((value) => (isValid(value) ? value : null));
  const pred = prediction ? prediction.values : [];
  const maxIdx = real.reduce<number>((acc, value, index) => (value !== null && (acc < 0 || value > (real[acc] as number)) ? index : acc), -1);

  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 38, right: 10, top: 22, bottom: 28 },
    legend: {
      top: 0,
      right: 0,
      textStyle: { color: '#90caf9', fontSize: 9 },
      itemWidth: 14,
      itemHeight: 6,
      data: ['实测', '下一刀预测']
    },
    tooltip: {
      trigger: 'axis',
      formatter: (params: any[]) => {
        let html = `支架 ${params[0].axisValue}`;
        params.forEach((item) => {
          const text = item.value === null || item.value === undefined ? '无效' : `${Number(item.value).toFixed(1)} MPa`;
          html += `<br>${item.marker}${item.seriesName}: <b>${text}</b>`;
        });
        return html;
      }
    },
    visualMap: {
      show: false,
      seriesIndex: 0,
      dimension: 1,
      pieces: [
        { max: store.warnMpa, color: '#00e676' },
        { min: store.warnMpa, max: store.dangerMpa, color: '#ff9100' },
        { min: store.dangerMpa, color: '#ff1744' }
      ]
    },
    xAxis: {
      type: 'category',
      name: '支架',
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      data: xs,
      axisLabel: { ...axisStyle, interval: 24 },
      axisLine: { lineStyle: { color: '#1e3a5a' } }
    },
    yAxis: {
      type: 'value',
      name: 'MPa',
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      min: 10,
      max: 55,
      axisLabel: { color: '#90caf9', fontSize: 9 },
      splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
    },
    series: [
      {
        name: '实测',
        type: 'line',
        symbol: 'none',
        connectNulls: false,
        data: real,
        lineStyle: { width: 1.5 },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(79,195,247,0.25)' },
              { offset: 1, color: 'rgba(79,195,247,0.02)' }
            ]
          }
        },
        markPoint:
          maxIdx < 0
            ? undefined
            : {
                symbolSize: 36,
                label: { fontSize: 9, color: '#fff' },
                data: [{ coord: [maxIdx, real[maxIdx]], value: (real[maxIdx] as number).toFixed(1), name: '最大' }]
              },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { type: 'dashed' },
          label: { fontSize: 9 },
          data: [
            {
              name: '预警',
              yAxis: store.warnMpa,
              lineStyle: { color: '#ff9100' },
              label: { color: '#ff9100', formatter: `预警 ${store.warnMpa}` }
            },
            {
              name: '危险',
              yAxis: store.dangerMpa,
              lineStyle: { color: '#ff1744' },
              label: { color: '#ff1744', formatter: `危险 ${store.dangerMpa}` }
            }
          ]
        }
      },
      {
        name: '下一刀预测',
        type: 'line',
        symbol: 'none',
        smooth: true,
        data: pred,
        lineStyle: { width: 1.5, type: 'dashed', color: '#e1bee7' },
        itemStyle: { color: '#e1bee7' }
      }
    ]
  });
}

function render() {
  if (!store.reading) {
    chart.clear();
    return;
  }
  renderLine();
}

watch(
  () => [store.reading, store.prediction, store.warnMpa, store.dangerMpa],
  () => render()
);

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
