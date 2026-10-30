<template>
  <ModulePanel :sub="subText">
    <template #title>
      {{ titleBase }} - <span class="mode-badge" :class="`mode-${mode}`">{{ modeText }}</span>
    </template>
    <template #actions>
      <!-- 预测模式：切换算法；选择从当前刀之后连续预测多少刀（10/20/30） -->
      <el-segmented
        v-if="!isActual && algorithmChoices.length > 1"
        v-model="selectedAlgorithm"
        :options="algorithmChoices"
        size="small"
        class="window-picker"
      />
      <el-segmented
        v-if="!isActual"
        v-model="forecastWindow"
        :options="FORECAST_OPTIONS"
        size="small"
        class="window-picker"
      />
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
import { HYDRAULIC, algorithmShort } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure, levelByThreshold } from '@/utils/format';
import type { CutValues, SurfaceCut, SurfaceForecast } from '@/api/types';

/**
 * 工作面压力分布 3D 颜色映射图（参照 Origin 的 3d_color_map）。
 *
 * 坐标：x=工作面距离、y=工作面宽度（支架数由数据决定）、z=顶板压力。
 * 实测取服务端 /api/v1/surface 返回的历史 items.values；预测取 forecast
 * （RF_LSTM 未来 1–30 刀连续递推，覆盖 10/20/30 刀），从当前推进位置接续实测，
 * 已推进的距离不再可视化预测值。
 */
const props = defineProps<{ mode: 'actual' | 'prediction' }>();

const FACE_WIDTH = 300;
const store = useScreenStore();
const isActual = computed(() => props.mode === 'actual');
const titleBase = '工作面压力分布';
const modeText = computed(() => (isActual.value ? '实测' : '预测'));
const forecast = computed<SurfaceForecast | null>(() => {
  const f = store.surface?.forecast ?? null;
  // 切换算法后，旧算法的曲面在响应返回前不显示
  return f && f.algorithm === store.surfaceAlgorithm ? f : null;
});
const emptyText = computed(() => {
  if (isActual.value) return '等待实测曲面…';
  if (forecast.value?.reason) return forecast.value.reason;
  return `等待 ${algorithmShort(selectedAlgorithm.value)} 预测曲面…`;
});
const statsLabel = computed(() =>
  isActual.value ? { max: '最大实测压力', avg: '平均实测压力' } : { max: '最大预测压力', avg: '平均预测压力' }
);

const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

/** 连续预测窗口：10/20/30 刀，指从当前刀之后连续预测多少刀 */
const FORECAST_OPTIONS = [
  { label: '10 刀', value: 10 },
  { label: '20 刀', value: 20 },
  { label: '30 刀', value: 30 }
];
const forecastWindow = ref(30);

/** 3D 预测算法的单选切换（同时叠加多个曲面会混在一起） */
const algorithmChoices = computed(() =>
  store.algorithmOptions.map((name) => ({ label: algorithmShort(name), value: name }))
);
const selectedAlgorithm = computed({
  get: () => store.surfaceAlgorithm || store.algorithmOptions[0] || 'RF_LSTM',
  set: (value: string) => {
    void store.loadSurface(300, value);
  }
});

const isValid = (value: number | null | undefined) => isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

interface SurfaceRow extends SurfaceCut {
  vals: CutValues;
  /** 预测模式下为未来第几刀（10/20/30） */
  horizon?: number;
}

/** 实测模式取历史刀；预测模式只取 forecast（未来 10/20/30 刀），不画已推进距离的预测值 */
const rows = computed<SurfaceRow[]>(() => {
  if (isActual.value) {
    return (store.surface?.items ?? [])
      .map((item) => ({ ...item, vals: item.values ?? [] }))
      .filter((item) => item.vals.length > 0 && item.vals.some((value) => isValid(value)));
  }
  return (forecast.value?.items ?? [])
    .filter((item) => item.horizon <= forecastWindow.value)
    .map((item) => ({
      cut_no: item.cut_no,
      distance_m: item.distance_m,
      cut_time: null,
      values: item.values,
      predicted: null,
      vals: item.values ?? [],
      horizon: item.horizon
    }))
    .filter((item) => item.vals.length > 0 && item.vals.some((value) => isValid(value)));
});

const nSupports = computed(
  () => store.surface?.n_supports || rows.value[0]?.vals.length || store.nSupports
);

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
  if (!rows.value.length) return `工作面压力分布 / ${emptyText.value}`;
  const first = rows.value[0];
  const last = rows.value[rows.value.length - 1];
  if (!isActual.value) {
    const base = forecast.value?.base_cut;
    const name = algorithmShort(forecast.value?.algorithm ?? selectedAlgorithm.value);
    return `连续 ${rows.value.length} 刀 · ${nSupports.value} 支架 · ${name}` +
      (base ? ` · 基准 #${base}` : '');
  }
  return `最近 ${rows.value.length} 刀 / ${nSupports.value} 个支架 / 实测 / 第 ${first.cut_no}–${last.cut_no} 刀`;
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

/** ECharts surface 需要规则网格：dataShape=[刀数, 支架数]，数据按刀号外层、支架内层排列。
 *  实测与预测使用同一坐标原点（最近 300 刀窗口的起点），预测轴从当前推进位置
 *  延伸到最后一个预测刀（第 10/20/30 刀），与实测轴的右端衔接。 */
function surfaceData(): {
  data: [number, number, number][];
  shape: [number, number];
  xMin: number;
  xMax: number;
  origin: number;
} {
  const data: [number, number, number][] = [];
  const list = rows.value;
  const n = nSupports.value;
  // 统一以实测窗口第一刀为原点，预测轴才能与实测轴落在同一条工作面距离坐标上
  const origin = store.surface?.items?.[0]?.distance_m
    ?? store.surface?.items?.[0]?.cut_no
    ?? list[0]?.distance_m
    ?? list[0]?.cut_no
    ?? 0;
  let xMax = 1;
  list.forEach((row) => {
    const x = Math.max(0, (row.distance_m ?? row.cut_no) - origin);
    xMax = Math.max(xMax, x);
    for (let i = 0; i < n; i += 1) {
      const y = ((i + 0.5) / n) * FACE_WIDTH;
      data.push([x, y, fillValue(row.vals, i)]);
    }
  });
  if (isActual.value) {
    // 实测保留至少 50 m 视角
    return { data, shape: [list.length, n], xMin: 0, xMax: Math.max(50, xMax), origin };
  }
  // 预测轴左端 = 当前最新一刀（基准刀）所在距离，右端 = 最后一个预测刀；
  // 随推进距离和预测刀数动态变化，不写死 300。
  const baseDistance = forecast.value?.base_distance_m ?? list[0]?.distance_m ?? 0;
  const xMin = Math.max(0, baseDistance - origin);
  return { data, shape: [list.length, n], xMin, xMax: Math.max(xMin + 1, xMax), origin };
}

/** 工作推进距离刻度：整数保持整数，带小数时固定保留 3 位（数据精度为 0.001 m）。
 *  先按 6 位消除浮点误差，避免整数刻度被误判成小数而显示成 100.000。 */
function formatDistanceTick(value: number): string {
  if (!Number.isFinite(value)) return String(value);
  const rounded = Number(value.toFixed(6));
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(3);
}

function buildOption() {
  const { data, shape, xMin, xMax, origin } = surfaceData();
  const maxZ = Math.max(60, Math.ceil((model.value.max ?? 60) / 5) * 5);
  return {
    backgroundColor: 'transparent',
    tooltip: {
      formatter: (params: any) => {
        const [x, y, z] = params.value as [number, number, number];
        const row = rows.value.find(
          (item) => Math.abs(Math.max(0, (item.distance_m ?? item.cut_no) - origin) - x) < 0.01
        );
        const cutLabel = row?.horizon
          ? `未来第 ${row.horizon} 刀（第 ${row.cut_no} 刀）`
          : row
            ? `第 ${row.cut_no} 刀`
            : '';
        return `${params.seriesName}${cutLabel ? `<br>${cutLabel}` : ''}<br>` +
          `工作面距离：${x.toFixed(1)} m<br>宽度：${y.toFixed(0)} m<br>顶板压力：<b>${z.toFixed(1)} MPa</b>`;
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
      min: xMin,
      max: xMax,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8, formatter: formatDistanceTick }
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
        name: isActual.value ? '实测压力' : `${algorithmShort(forecast.value?.algorithm ?? selectedAlgorithm.value)} 未来预测`,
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
  () => [store.surface, store.warnMpa, store.dangerMpa, forecastWindow.value],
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

.window-picker {
  flex-shrink: 0;
  margin-left: 6px;
}

.window-picker :deep(.el-segmented__item) {
  padding: 0 7px;
  font-size: 11px;
}
</style>
