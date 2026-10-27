<template>
  <ModulePanel title="工作面围岩压力反演（3D）" :sub="subText">
    <template #stats>
      <StatBox label="最大反演压力" :value="`${fmt(stats.max, 1)} MPa`" :level="stats.maxLevel" />
      <StatBox label="平均反演压力" :value="`${fmt(stats.avg, 1)} MPa`" />
      <StatBox label="超预警区占比" :value="`${stats.overShare.toFixed(1)}%`" :level="stats.shareLevel" />
    </template>

    <div class="chart-wrap">
      <div ref="chartEl" class="module-chart"></div>
      <div v-if="!store.reading" class="chart-empty">等待服务端数据…</div>
      <div v-else-if="!model.points.length" class="chart-empty">本刀无有效支架压力</div>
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

/**
 * 工作面围岩压力 3D 反演。
 *
 * 数据只来自服务端推送的当前刀 172 个支架压力，不生成随机点：
 * 支架沿工作面长度方向等距分布，压力向宽度和深度方向做固定衰减，形成三维压力场。
 * 无效读数（移架/未初撑、超量程）不参与反演。
 */
const FACE_LENGTH = 1000;
const FACE_WIDTH = 300;
const SEAM_THICKNESS = 30;
/** 每个支架生成的采样点数；越密越像体积云，但会拖慢 3D 渲染 */
const POINTS_PER_SUPPORT = 16;

const store = useScreenStore();
const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const axisStyle = { color: '#90caf9', fontSize: 8 };

interface FieldPoint {
  /** [工作面长度, 宽度, 深度, 反演压力] */
  value: [number, number, number, number];
  /** 用于区分正常区与超预警区，渲染时拆成两组 */
  high: boolean;
}

/** 确定性伪随机：同一支架/采样点在不同刀之间位置不变，避免画面闪烁 */
function noise(a: number, b: number, salt: number): number {
  const value = Math.sin(a * 12.9898 + b * 78.233 + salt * 37.719) * 43758.5453;
  return value - Math.floor(value);
}

const model = computed(() => {
  const reading = store.reading;
  const points: FieldPoint[] = [];
  if (!reading) return { points, max: null as number | null, avg: null as number | null, overShare: 0, validSupports: 0 };

  const supports = reading.values.length;
  const spacing = FACE_LENGTH / supports;
  let max = 0;
  let sum = 0;
  let over = 0;
  let validSupports = 0;

  reading.values.forEach((raw, index) => {
    if (!isValidPressure(raw, HYDRAULIC.minValid, HYDRAULIC.maxValid)) return;
    const pressure = raw as number;
    validSupports += 1;
    // 172 个支架沿 1000 m 工作面长度方向等距分布
    const supportX = ((index + 0.5) / supports) * FACE_LENGTH;
    for (let k = 0; k < POINTS_PER_SUPPORT; k += 1) {
      // 首个采样点固定在工作面中部顶板，保证最大值等于该支架实测压力
      const x = k === 0 ? supportX : Math.min(FACE_LENGTH, Math.max(0, supportX + (noise(index, k, 1) - 0.5) * spacing * 1.6));
      const y = k === 0 ? FACE_WIDTH / 2 : noise(index, k, 2) * FACE_WIDTH;
      const z = k === 0 ? 0 : noise(index, k, 3) * SEAM_THICKNESS;
      // 工作面中部压力最高，向两侧煤壁略微衰减；压力由顶板向底板衰减
      const lateral = 1 - 0.15 * (Math.abs(y - FACE_WIDTH / 2) / (FACE_WIDTH / 2));
      const depth = 1 - 0.22 * (z / SEAM_THICKNESS);
      const value = Number((pressure * lateral * depth).toFixed(2));
      points.push({ value: [x, y, z, value], high: value >= store.warnMpa });
      max = Math.max(max, value);
      sum += value;
      if (value >= store.warnMpa) over += 1;
    }
  });

  return {
    points,
    max: points.length ? max : null,
    avg: points.length ? sum / points.length : null,
    overShare: points.length ? (over / points.length) * 100 : 0,
    validSupports
  };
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

const subText = computed(() => {
  const reading = store.reading;
  if (!reading) return '1000m×300m×30m / 等待数据';
  return `1000m×300m×30m / 第 ${reading.cut_no} 刀 · ${model.value.validSupports}/${reading.values.length} 个支架压力插值`;
});

function buildOption() {
  const normal = model.value.points.filter((point) => !point.high).map((point) => point.value);
  const high = model.value.points.filter((point) => point.high).map((point) => point.value);
  return {
    backgroundColor: 'transparent',
    tooltip: {
      formatter: (params: any) => {
        const [x, y, z, value] = params.value as [number, number, number, number];
        return `${params.seriesName}<br>工作面长度：${x.toFixed(0)} m<br>宽度：${y.toFixed(0)} m<br>深度：${z.toFixed(0)} m<br>反演压力：<b>${value.toFixed(1)} MPa</b>`;
      }
    },
    visualMap: {
      show: true,
      min: 10,
      max: 50,
      dimension: 3,
      seriesIndex: [0, 1],
      left: 6,
      top: 'center',
      itemWidth: 12,
      itemHeight: 70,
      textStyle: { color: '#90caf9', fontSize: 9 },
      inRange: {
        color: ['#313695', '#4575b4', '#74add1', '#abd9e9', '#e0f3f8', '#ffffbf', '#fee090', '#fdae61', '#f46d43', '#d73027', '#a50026']
      }
    },
    xAxis3D: {
      type: 'value',
      name: '工作面长度(m)',
      min: 0,
      max: FACE_LENGTH,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { ...axisStyle, interval: 250 }
    },
    yAxis3D: {
      type: 'value',
      name: '宽度(m)',
      min: 0,
      max: FACE_WIDTH,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: axisStyle
    },
    zAxis3D: {
      type: 'value',
      name: '深度(m)',
      min: 0,
      max: SEAM_THICKNESS,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: axisStyle
    },
    grid3D: {
      boxWidth: 300,
      boxHeight: 50,
      boxDepth: 90,
      viewControl: {
        distance: 240,
        alpha: 30,
        beta: 42,
        autoRotate: true,
        autoRotateSpeed: 5,
        minDistance: 140,
        maxDistance: 480,
        panMouseButton: 'left',
        rotateMouseButton: 'right'
      },
      light: { main: { intensity: 1.2, shadow: true, shadowQuality: 'high' }, ambient: { intensity: 0.3 } },
      axisPointer: { lineStyle: { color: '#ff9100' } },
      axisLine: { lineStyle: { color: '#1e3a5a' } },
      postEffect: { enable: true, bloom: { enable: true, bloomIntensity: 0.1 } }
    },
    series: [
      {
        name: '正常压力',
        type: 'scatter3D',
        data: normal,
        symbolSize: 4,
        itemStyle: { opacity: 0.62 },
        emphasis: { itemStyle: { color: '#ffeb3b' } }
      },
      {
        name: '超预警压力',
        type: 'scatter3D',
        data: high,
        symbolSize: 6,
        itemStyle: { opacity: 0.95 },
        emphasis: { itemStyle: { color: '#ffeb3b' } }
      }
    ]
  };
}

function render() {
  if (!store.reading || !model.value.points.length) {
    chart.clear();
    return;
  }
  // 合并更新：保留用户旋转/缩放后的视角，只替换数据
  chart.setOption(buildOption(), false);
}

watch(
  () => [store.reading, store.warnMpa, store.dangerMpa],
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
