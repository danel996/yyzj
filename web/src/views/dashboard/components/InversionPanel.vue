<template>
  <ModulePanel :sub="subText">
    <template #title>
      {{ titleBase }} - <span class="mode-badge" :class="`mode-${mode}`">{{ modeText }}</span>
    </template>
    <template #stats>
      <StatBox :label="statsLabel.max" :value="`${fmt(stats.max, 1)} MPa`" :level="stats.maxLevel" />
      <StatBox :label="statsLabel.avg" :value="`${fmt(stats.avg, 1)} MPa`" />
      <StatBox label="超预警区占比" :value="`${stats.overShare.toFixed(1)}%`" :level="stats.shareLevel" />
    </template>

    <div class="chart-wrap">
      <div ref="chartEl" class="module-chart"></div>
      <div v-if="!hasData" class="chart-empty">{{ emptyText }}</div>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import 'echarts-gl';
import ModulePanel from '@/components/ModulePanel.vue';
import StatBox from '@/components/StatBox.vue';
import { useECharts } from '@/composables/useECharts';
import { HYDRAULIC } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure, levelByThreshold } from '@/utils/format';
import type { CutValues, SurfaceCut } from '@/api/types';

/**
 * 工作面围岩压力 3D 颜色映射图（参照 Origin 的 3d_color_map）。
 *
 * 坐标：x=工作面距离（最近 N 刀的推进距离）、y=工作面宽度（172 个支架）、z=顶板压力。
 * 实测/预测分别取服务端 /api/v1/surface 返回的 values / predicted，绘制成
 * 连续 surface 曲面；颜色按压力值映射，黑色网格线，右侧色标。
 */
const props = defineProps<{ mode: 'actual' | 'prediction' }>();

const FACE_WIDTH = 300;
const store = useScreenStore();
const isActual = computed(() => props.mode === 'actual');
const titleBase = '工作面围岩压力';
const modeText = computed(() => (isActual.value ? '实测' : '预测'));
const emptyText = computed(() => (isActual.value ? '等待实测曲面…' : '等待预测曲面…'));
const statsLabel = computed(() =>
  isActual.value ? { max: '最大实测压力', avg: '平均实测压力' } : { max: '最大预测压力', avg: '平均预测压力' }
);

const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const isValid = (value: number | null | undefined) => isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

interface SurfaceRow extends SurfaceCut {
  vals: CutValues;
}

const rows = computed<SurfaceRow[]>(() => {
  const items = store.surface?.items ?? [];
  return items
    .map((item) => ({ ...item, vals: (isActual.value ? item.values : item.predicted) ?? [] }))
    .filter((item) => item.vals.length > 0 && item.vals.some((value) => isValid(value)));
});

const nSupports = computed(() => store.surface?.n_supports || store.nSupports);

const model = computed(() => {
  const valid = rows.value.flatMap((row) => row.vals.filter((value): value is number => isValid(value)));
  if (!valid.length) return { max: null as number | null, avg: null as number | null, overShare: 0, rowCount: rows.value.length };
  const max = Math.max(...valid);
  const avg = valid.reduce((sum, value) => sum + value, 0) / valid.length;
  const over = valid.filter((value) => value >= store.warnMpa).length;
  return { max, avg, overShare: (over / valid.length) * 100, rowCount: rows.value.length };
});

const stats = computed(() => {
  const { max, avg, overShare } = model.value;
  return {
    max,
    avg,
    overShare,
    maxLevel: max === null ? 0 : levelByThreshold(max, store.warnMpa, store.dangerMpa),
    shareLevel: overShare >= 20 ? 2 : overShare > 0 ? 1 : 0
  };
});

const hasData = computed(() => rows.value.length > 0 && model.value.max !== null);

const subText = computed(() => {
  if (!rows.value.length) return `1000m×300m / ${emptyText.value}`;
  const first = rows.value[0];
  const last = rows.value[rows.value.length - 1];
  return `最近 ${rows.value.length} 刀 / ${nSupports.value} 个支架 / ${isActual.value ? '实测' : '模型预测'} / 第 ${first.cut_no}–${last.cut_no} 刀`;
});

/** 同一刀内无效支架用最近有效值补齐，避免曲面出现空洞 */
function fillValue(values: CutValues, index: number): number {
  const raw = values[index];
  if (isValid(raw)) return raw as number;
  for (let offset = 1; offset < values.length; offset += 1) {
    const left = values[index - offset];
    const right = values[index + offset];
    if (isValid(left)) return left as number;
    if (isValid(right)) return right as number;
  }
  return 0;
}

/** ECharts surface 需要规则网格：dataShape=[刀数, 支架数]，数据按刀号外层、支架内层排列 */
function surfaceData(): { data: [number, number, number][]; shape: [number, number]; xMax: number } {
  const data: [number, number, number][] = [];
  const list = rows.value;
  const n = nSupports.value;
  const firstX = list[0]?.distance_m ?? list[0]?.cut_no ?? 0;
  let xMax = 1;
  list.forEach((row) => {
    const x = Math.max(0, (row.distance_m ?? row.cut_no) - firstX);
    xMax = Math.max(xMax, x);
    for (let i = 0; i < n; i += 1) {
      const y = ((i + 0.5) / n) * FACE_WIDTH;
      data.push([x, y, fillValue(row.vals, i)]);
    }
  });
  return { data, shape: [list.length, n], xMax: Math.max(50, xMax) };
}

function buildOption() {
  const { data, shape, xMax } = surfaceData();
  const maxZ = Math.max(60, Math.ceil((model.value.max ?? 60) / 5) * 5);
  return {
    backgroundColor: 'transparent',
    tooltip: {
      formatter: (params: any) => {
        const [x, y, z] = params.value as [number, number, number];
        return `${params.seriesName}<br>工作面距离：${x.toFixed(0)} m<br>宽度：${y.toFixed(0)} m<br>顶板压力：<b>${z.toFixed(1)} MPa</b>`;
      }
    },
    visualMap: {
      show: true,
      min: 0,
      max: maxZ,
      dimension: 2,
      seriesIndex: 0,
      right: 10,
      top: 'middle',
      itemWidth: 14,
      itemHeight: 92,
      text: [String(maxZ), '0'],
      textStyle: { color: '#90caf9', fontSize: 9 },
      inRange: {
        color: ['#2b0a6b', '#3b0f8f', '#2f37c8', '#1e88e5', '#00bcd4', '#43a047', '#c6e600', '#ffeb3b', '#ff9800', '#e53935', '#b71c1c']
      }
    },
    xAxis3D: {
      type: 'value',
      name: '工作面距离(m)',
      min: 0,
      max: xMax,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8 }
    },
    yAxis3D: {
      type: 'value',
      name: '工作面宽度(m)',
      min: 0,
      max: FACE_WIDTH,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8 }
    },
    zAxis3D: {
      type: 'value',
      name: '顶板压力(MPa)',
      min: 0,
      max: maxZ,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8 }
    },
    grid3D: {
      boxWidth: 300,
      boxHeight: 100,
      boxDepth: 90,
      // 留出四周安全边距：轴名称、刻度不被面板边缘裁掉
      left: '3%',
      top: '2%',
      width: '94%',
      height: '94%',
      viewControl: {
        distance: 290,
        alpha: 30,
        beta: 40,
        autoRotate: false,
        minDistance: 140,
        maxDistance: 480,
        panMouseButton: 'left',
        rotateMouseButton: 'right'
      },
      light: { main: { intensity: 1.2, shadow: true, shadowQuality: 'high' }, ambient: { intensity: 0.3 } },
      axisPointer: { lineStyle: { color: '#ff9100' } },
      axisLine: { lineStyle: { color: '#1e3a5a' } },
      postEffect: { enable: false }
    },
    series: [
      {
        name: isActual.value ? '实测压力' : '预测压力',
        type: 'surface',
        coordinateSystem: 'cartesian3D',
        data,
        dataShape: shape,
        shading: 'color',
        wireframe: {
          show: true,
          lineStyle: { color: 'rgba(0,0,0,0.32)', width: 0.4 }
        },
        itemStyle: { opacity: 0.96 },
        emphasis: { itemStyle: { opacity: 1 } }
      }
    ]
  };
}

function render() {
  if (!hasData.value) {
    chart.clear();
    return;
  }
  // 合并更新：保留用户旋转/缩放后的视角，只替换数据
  chart.setOption(buildOption(), false);
}

watch(
  () => [store.surface, store.warnMpa, store.dangerMpa],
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
