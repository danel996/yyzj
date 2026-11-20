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
      <div v-if="showLoading" class="chart-loading">
        <span class="chart-spinner" aria-hidden="true"></span>
        <span>{{ loadingText }}</span>
      </div>
      <div v-else-if="!hasData" class="chart-empty">{{ emptyText }}</div>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import '@/utils/echarts-gl';
import ModulePanel from '@/components/ModulePanel.vue';
import StatBox from '@/components/StatBox.vue';
import { useECharts } from '@/composables/useECharts';
import { HYDRAULIC, SURFACE_WINDOW_CUTS, algorithmShort } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure, levelByThreshold } from '@/utils/format';
import type { CutValues, SurfaceCut, SurfaceForecast } from '@/api/types';

/**
 * 工作面压力分布 3D 颜色映射图（参照 Origin 的 3d_color_map）。
 *
 * 坐标：x=工作面距离、y=工作面宽度（支架数 × 架间距，取自面配置）、z=顶板压力。
 * 实测取服务端 /api/v1/surface 返回的历史 items.values（被驳回的刀不返回；
 * 待处理的刀照常画，悬停提示“待处理”）；预测取 forecast（未来 1–30 刀连续递推，
 * 覆盖 10/20/30 刀），第 h 刀的刀号 = 当前刀 K + h（跳号标定后从 K+1 起算），
 * 第 1 刀与预测面板用同一份数值，已推进的距离不再可视化预测值。
 */
const props = defineProps<{ mode: 'actual' | 'prediction' }>();

const store = useScreenStore();
const isActual = computed(() => props.mode === 'actual');
const titleBase = '工作面压力分布';
const modeText = computed(() => (isActual.value ? '实测' : '预测'));

/** 工作面宽度（T14）：支架数 × 架间距，取自面配置（ALZ 应为 221 × 1.75 = 386.75 m）；
 *  面配置缺失时退回面长度，再缺失时用旧的 300 m 兜底。 */
const faceWidth = computed(() => {
  const face = store.faces.find((item) => item.id === store.faceId);
  const n = store.surface?.n_supports || store.nSupports;
  if (face?.support_spacing_m && n) return n * face.support_spacing_m;
  if (face?.face_length_m) return face.face_length_m;
  return 300;
});
/** 预测数据：切换算法时保留上一份曲面直到新数据到达，避免整块图先消失再重绘 */
const forecast = computed<SurfaceForecast | null>(() => store.surface?.forecast ?? null);
/** 所选算法与当前曲面算法不一致 = 正在切换（本地缓存未命中时会出现） */
const switching = computed(
  () => !isActual.value && !!forecast.value && forecast.value.algorithm !== store.surfaceAlgorithm
);
/** 切换算法时的本地 loading：先让遮罩上屏，再触发请求与 3D 重绘，曲面画完后自动收起 */
const switchLoading = ref(false);
/** 切换期间先本地记录选择，让分段控件立即切到新算法，不等重活做完 */
const pendingAlgorithm = ref('');
let switchSeq = 0;
const emptyText = computed(() => {
  if (isActual.value) return '等待实测曲面…';
  if (switching.value) return `切换 ${algorithmShort(store.surfaceAlgorithm)} 中…`;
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
  get: () => {
    const options = store.algorithmOptions;
    if (pendingAlgorithm.value && options.includes(pendingAlgorithm.value)) return pendingAlgorithm.value;
    if (options.includes(store.surfaceAlgorithm)) return store.surfaceAlgorithm;
    return options[0] ?? store.surfaceAlgorithm ?? 'RF_LSTM';
  },
  set: (value: string) => {
    void switchAlgorithm(value);
  }
});

/** 等浏览器真正画完一帧：3D 曲面重绘是同步重活，loading 必须先上屏才不会被卡住 */
function afterPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

/**
 * 切换 3D 曲面算法。
 *
 * 先更新分段控件并等一帧把 loading 画出来，再请求/重绘；新曲面画完后再收起
 * loading。快速连续切换时由最后一次负责收尾，旧请求的响应由 store 按序丢弃。
 */
async function switchAlgorithm(value: string) {
  if (value === store.surfaceAlgorithm && !switchLoading.value) {
    pendingAlgorithm.value = '';
    return;
  }
  const seq = ++switchSeq;
  pendingAlgorithm.value = value;
  switchLoading.value = true;
  await nextTick();
  await afterPaint();
  if (seq !== switchSeq) return;
  try {
    await store.loadSurface(SURFACE_WINDOW_CUTS, value);
  } finally {
    if (seq === switchSeq) {
      pendingAlgorithm.value = '';
      await nextTick();
      await afterPaint();
      switchLoading.value = false;
    }
  }
}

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

/** 算法切换/曲面加载时盖住图表的 loading，曲面更新后自动关闭 */
const showLoading = computed(() => !isActual.value && (switchLoading.value || store.surfaceLoading));
const loadingText = computed(() => {
  const name = algorithmShort(selectedAlgorithm.value);
  return hasData.value ? `正在切换 ${name}…` : `正在加载 ${name} 曲面…`;
});

/** 色标 / z 轴范围：实测固定 0–60 MPa，便于不同时刻直接对照；
 *  预测按自身数值范围收紧——预测值通常集中在 30 MPa 附近，
 *  沿用 0–60 会把整片曲面压成同一档色、也看不出刀与刀之间的起伏。 */
const zRange = computed(() => {
  if (isActual.value) return { min: 0, max: HYDRAULIC.maxValid, adaptive: false };
  const valid = rows.value.flatMap((row) => row.vals.filter((value): value is number => isValid(value)));
  if (!valid.length) return { min: 0, max: HYDRAULIC.maxValid, adaptive: false };
  let min = Math.min(...valid);
  let max = Math.max(...valid);
  // 至少保留 5 MPa 跨度：范围过窄会把正常的数值抖动放大成虚假的尖峰
  const MIN_SPAN = 5;
  if (max - min < MIN_SPAN) {
    const mid = (min + max) / 2;
    min = mid - MIN_SPAN / 2;
    max = mid + MIN_SPAN / 2;
  }
  return {
    min: Math.max(0, Math.floor(min)),
    max: Math.ceil(max),
    adaptive: true
  };
});

const subText = computed(() => {
  if (!rows.value.length) return `工作面压力分布 / ${emptyText.value}`;
  const first = rows.value[0];
  const last = rows.value[rows.value.length - 1];
  if (!isActual.value) {
    const base = forecast.value?.base_cut;
    const name = algorithmShort(forecast.value?.algorithm ?? selectedAlgorithm.value);
    const suffix = switching.value ? ` · 切换至 ${algorithmShort(store.surfaceAlgorithm)} 中…` : '';
    return `连续 ${rows.value.length} 刀 · ${nSupports.value} 支架 · ${name}` +
      (base ? ` · 基准 #${base}` : '') + suffix;
  }
  return `最近 ${rows.value.length} 刀 / ${nSupports.value} 个支架 / 实测 / 第 ${first.cut_no}–${last.cut_no} 刀`;
});

/** 同一刀内无效支架用两侧最近有效值线性插值，避免曲面出现 0 值深坑。
 *  整刀无效已在 rows 过滤，走到最后回退 0 只是理论兜底。 */
function fillValue(values: CutValues, index: number): number {
  const raw = values[index];
  if (isValid(raw)) return raw as number;
  let left = -1;
  let right = -1;
  for (let i = index - 1; i >= 0; i -= 1) {
    if (isValid(values[i])) {
      left = i;
      break;
    }
  }
  for (let i = index + 1; i < values.length; i += 1) {
    if (isValid(values[i])) {
      right = i;
      break;
    }
  }
  if (left >= 0 && right >= 0) {
    const a = values[left] as number;
    const b = values[right] as number;
    return a + ((b - a) * (index - left)) / (right - left);
  }
  if (left >= 0) return values[left] as number;
  if (right >= 0) return values[right] as number;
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
  const width = faceWidth.value;
  list.forEach((row) => {
    const x = Math.max(0, (row.distance_m ?? row.cut_no) - origin);
    xMax = Math.max(xMax, x);
    for (let i = 0; i < n; i += 1) {
      const y = ((i + 0.5) / n) * width;
      data.push([x, y, fillValue(row.vals, i)]);
    }
  });
  if (isActual.value) {
    // 实测保留至少 50 m 视角
    return { data, shape: [list.length, n], xMin: 0, xMax: Math.max(50, Math.ceil(xMax)), origin };
  }
  // 预测轴左端 = 当前最新一刀（基准刀）所在距离，右端 = 最后一个预测刀；
  // 随推进距离和预测刀数动态变化，不写死窗口刀数。取整以避免 3 位小数刻度挤在原点。
  const baseDistance = forecast.value?.base_distance_m ?? list[0]?.distance_m ?? 0;
  const xMin = Math.max(0, Math.floor(baseDistance - origin));
  return { data, shape: [list.length, n], xMin, xMax: Math.max(xMin + 1, Math.ceil(xMax)), origin };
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
  // 实测固定 0–60 MPa，预测用自适应色标范围（见 zRange）
  const { min: zMin, max: zMax } = zRange.value;
  return {
    backgroundColor: 'transparent',
    graphic: [
      {
        type: 'text',
        right: 4,
        top: 2,
        silent: true,
        style: { text: '顶板压力/MPa', fill: '#90caf9', fontSize: 9 }
      }
    ],
    tooltip: {
      formatter: (params: any) => {
        const [x, y, z] = params.value as [number, number, number];
        const row = rows.value.find(
          (item) => Math.abs(Math.max(0, (item.distance_m ?? item.cut_no) - origin) - x) < 0.01
        );
        // 待处理的刀照常画，但悬停提示如实标出（T15）
        const pendingMark = row && !row.horizon && row.status === 'pending' ? '（待处理）' : '';
        const cutLabel = row?.horizon
          ? `未来第 ${row.horizon} 刀（第 ${row.cut_no} 刀）`
          : row
            ? `第 ${row.cut_no} 刀${pendingMark}`
            : '';
        return `${params.seriesName}${cutLabel ? `<br>${cutLabel}` : ''}<br>` +
          `工作面距离：${x.toFixed(1)} m<br>工作面长度：${y.toFixed(0)} m<br>顶板压力：<b>${z.toFixed(1)} MPa</b>`;
      }
    },
    visualMap: {
      show: true,
      min: zMin,
      max: zMax,
      dimension: 2,
      seriesIndex: 0,
      right: 10,
      top: 22,
      itemWidth: 14,
      itemHeight: 78,
      text: [String(zMax), String(zMin)],
      textStyle: { color: '#90caf9', fontSize: 9 },
      // 参考图（3d_color_map.jpg）的 jet 色序：深紫→蓝→青→绿→黄→红→深红
      // 深色大屏下保留深蓝起点，但避免低值完全融入背景
      inRange: {
        color: [
          '#2a0a5e',
          '#1b2fd6',
          '#0b6df0',
          '#00b8ff',
          '#00e5c0',
          '#00c853',
          '#a8e000',
          '#ffe600',
          '#ffa000',
          '#ff3d00',
          '#e53935',
          '#b71c1c'
        ]
      }
    },
    xAxis3D: {
      type: 'value',
      name: '工作面距离(m)',
      nameGap: 30,
      min: xMin,
      max: xMax,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8, margin: 6, formatter: formatDistanceTick }
    },
    yAxis3D: {
      type: 'value',
      name: '工作面长度(m)',
      nameGap: 28,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      min: 0,
      max: faceWidth.value,
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8, margin: 6 }
    },
    zAxis3D: {
      type: 'value',
      name: '顶板压力(MPa)',
      nameGap: 14,
      min: zMin,
      max: zMax,
      nameTextStyle: { color: '#90caf9', fontSize: 9 },
      axisLine: { lineStyle: { color: '#90caf9' } },
      axisLabel: { color: '#90caf9', fontSize: 8, margin: 6 }
    },
    grid3D: {
      boxWidth: 300,
      boxHeight: 100,
      boxDepth: 90,
      // 留出四周安全边距：轴名称、刻度不被面板边缘裁掉
      left: '5%',
      top: '3%',
      width: '82%',
      height: '84%',
      viewControl: {
        distance: 305,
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
      // 参考图的网格：浅色坐标网格 + 低透明度曲面线框（0.22）；不用默认的黑色 0.5 逐点线框，否则会糊成黑面
      splitLine: { show: true, lineStyle: { color: 'rgba(144,202,249,0.16)', width: 1 } },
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
        // 保留细网格以便看出“每刀 × 每支架”的数据结构，但透明度很低，不会把颜色压成黑面
        wireframe: {
          show: true,
          lineStyle: { color: 'rgba(6, 18, 38, 0.22)', width: 0.4 }
        },
        itemStyle: { opacity: 1 },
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

.chart-loading {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: rgba(4, 12, 22, 0.55);
  color: var(--screen-dim);
  font-size: 12px;
  letter-spacing: 0.5px;
}

.chart-spinner {
  width: 26px;
  height: 26px;
  border: 2px solid rgba(79, 195, 247, 0.2);
  border-top-color: var(--screen-accent);
  border-radius: 50%;
  animation: chart-spin 0.8s linear infinite;
}

@keyframes chart-spin {
  to {
    transform: rotate(360deg);
  }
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
