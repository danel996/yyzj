<template>
  <ModulePanel :sub="isActual ? subText : ''">
    <template #title>
      {{ titleText }} - <span class="mode-badge" :class="`mode-${mode}`">{{ modeText }}</span>
      <span v-if="isActual && usingLive" class="live-badge" title="按 OPC 采集周期实时刷新，未落库">实时</span>
    </template>
    <template #actions>
      <!-- 预测面板只显示算法勾选（算法列表由系统算法配置决定） -->
      <el-checkbox-group v-if="!isActual && store.algorithmOptions.length" v-model="picked" size="small"
        class="algo-picker" @change="onPick">
        <el-checkbox v-for="name in store.algorithmOptions" :key="name" :value="name"
          :disabled="picked.length <= 1 && picked[0] === name" :title="checkboxTitle(name)">
          {{ algorithmShort(name) }}
        </el-checkbox>
      </el-checkbox-group>
      <!-- 默认所有已勾选曲线同等显示；勾选后高亮最优曲线，其余变暗 -->
      <el-checkbox
        v-if="!isActual && seriesList.length > 1"
        v-model="highlightBest"
        size="small"
        class="best-toggle"
        title="在已勾选算法中高亮最优曲线，其余曲线变暗"
      >
        高亮最优
      </el-checkbox>
    </template>
    <template #stats>
      <StatBox v-if="!isActual" label="预测目标" :value="targetCutText" />
      <StatBox :label="statsLabel.max" :value="`${fmt(stats.max, 1)} MPa`" />
      <StatBox label="超限" :value="`${stats.over} 个`" :level="stats.overLevel" />
      <StatBox :label="statsLabel.avg" :value="`${fmt(stats.avg, 1)} MPa`" />
    </template>

    <!-- 预测面板明确“预测的是哪一刀”：目标刀号、推进距离与基准刀 -->
    <div v-if="!isActual" class="panel-meta" :title="predictionSubText">{{ predictionSubText }}</div>

    <!-- 空态蒙层放在图表容器外层：ECharts 会独占容器子节点，Vue 不再管理其内部 DOM -->
    <div class="chart-wrap">
      <div ref="chartEl" class="module-chart"></div>
      <div v-if="!hasData" class="chart-empty">{{ emptyText }}</div>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import ModulePanel from '@/components/ModulePanel.vue';
import StatBox from '@/components/StatBox.vue';
import { HYDRAULIC, algorithmColor, algorithmShort, algorithmText } from '@/constants/screen';
import type { AlgorithmSeries } from '@/api/types';
import { useScreenStore } from '@/store/modules/screen';
import { useECharts } from '@/composables/useECharts';
import {
  THRESHOLD_LEGEND,
  THRESHOLD_LEGEND_TEXT,
  thresholdLegendItem,
  thresholdLegendTooltip,
  thresholdSeries,
  useThresholdToggle
} from '@/utils/thresholdLegend';
import { fmt, isValidPressure, levelByThreshold } from '@/utils/format';
import { RenderPlanner, createThrottle } from '@/utils/renderThrottle';
import {
  actualPanelSub,
  actualPanelTitle,
  currentCutDistance,
  currentCutNo,
  predictionPanelSub,
  predictionPanelTitle
} from '@/utils/panelTitle';

/**
 * 液压支架工作压力面板。
 *
 * 刀号口径（2026-11-18 定稿）：
 * 当前刀 K = 最近识别出的那一刀（标定后取标定值）；
 * - mode='actual'     → 标题「第 K 刀 实测」，曲线优先用 OPC 实时轮廓；
 * - mode='prediction' → 标题「第 K+1 刀 预测」，副标题注明基准第 M 刀实测与缺口。
 * 预测模式下可勾选 1 个或多个算法，选择写入 settings.algorithms，与右侧输出面板、历史抽屉共享。
 */
const props = defineProps<{ mode: 'actual' | 'prediction' }>();

const store = useScreenStore();
const isActual = computed(() => props.mode === 'actual');
const modeText = computed(() => (isActual.value ? '实测' : '预测'));
const emptyText = computed(() => {
  if (isActual.value) return '等待实测数据…';
  const p = store.prediction;
  if (!p) return '等待预测数据…';
  return `第 ${p.target_cut} 刀暂无预测（所选算法未产出）`;
});

/** checkbox 的悬浮提示：缺数据的算法把原因放在 title 里，不在面板上占文本 */
function checkboxTitle(name: string): string {
  const reason = store.prediction?.missing?.[name];
  return reason ? `${algorithmText(name)}（${reason}）` : algorithmText(name);
}

const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);
/** 预警/危险线开关：默认隐藏，图例点击后在重绘间保持 */
const thresholdToggle = useThresholdToggle(chart);

/** 面板本地勾选：与 store 的全局选择双向同步 */
const picked = ref<string[]>([...store.selectedAlgorithms]);
/** 是否高亮最优：默认关闭，已勾选曲线同等显示；勾选后高亮留出 MAE 最优、其余变暗。 */
const highlightBest = ref(false);
watch(
  () => store.selectedAlgorithms,
  (value) => {
    picked.value = [...value];
  },
  { deep: true }
);

async function onPick(value: Array<string | number | boolean>) {
  const names = value.filter((item): item is string => typeof item === 'string');
  if (!names.length) {
    // 至少保留 1 项选中（禁用最后一格的取消也会走到这里，兜底一次）
    picked.value = [store.selectedAlgorithms[0] ?? store.algorithmOptions[0] ?? 'RF_LSTM'];
    return;
  }
  try {
    await store.setAlgorithms(names);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '算法选择保存失败');
  }
}

const axisStyle = { color: '#90caf9', fontSize: 8 };
const isValid = (value: number | null | undefined) => isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

/** 当前要画的预测曲线（按勾选顺序）；实测模式为空 */
const seriesList = computed<AlgorithmSeries[]>(() => (isActual.value ? [] : store.predictionSeries));

/** 训练留出集 MAE（/status.algorithms[x].metrics.holdout_mae），“最优”的唯一判定依据 */
function holdoutMae(name: string): number | null {
  const metrics = store.algorithms?.[name]?.metrics as Record<string, unknown> | null | undefined;
  const value = metrics?.holdout_mae;
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

/** 已勾选算法中留出 MAE 最优：只用于“高亮最优”曲线 */
const selectedBestAlgorithm = computed<string | null>(() => {
  if (isActual.value) return null;
  const scored = seriesList.value
    .map((series) => ({ name: series.algorithm, mae: holdoutMae(series.algorithm) }))
    .filter((item): item is { name: string; mae: number } => item.mae !== null);
  if (scored.length < 2) return null;
  return scored.reduce((a, b) => (b.mae < a.mae ? b : a)).name;
});

/** 曲线高亮算法：仅在开启“高亮最优”时返回已勾选算法中的 MAE 最优；
 *  未开启时不造“最优”，所有曲线按普通样式显示。 */
const bestAlgorithm = computed<string | null>(() =>
  isActual.value || !highlightBest.value ? null : selectedBestAlgorithm.value
);

/** 绘制顺序：最优置顶（最后绘制、层级最高），其余保持勾选顺序 */
const orderedSeries = computed<AlgorithmSeries[]>(() => {
  const best = bestAlgorithm.value;
  if (!best) return seriesList.value;
  const bestSeries = seriesList.value.find((series) => series.algorithm === best);
  if (!bestSeries) return seriesList.value;
  return [bestSeries, ...seriesList.value.filter((series) => series.algorithm !== best)];
});

/** 算法名 → 完整曲线信息（tooltip 用算法名做键，显示标题与版本） */
const seriesMeta = computed<Record<string, AlgorithmSeries>>(() =>
  Object.fromEntries(seriesList.value.map((series) => [series.algorithm, series]))
);
/** 统计卡片与最大点只按“最优算法”（没有最优时取第一条）计算 */
const primary = computed<AlgorithmSeries | null>(() => orderedSeries.value[0] ?? null);

/** 实测面板：OPC 采集周期内的实时轮廓优先，没有 live 时回退到最近一刀已落库读数 */
const liveValues = computed<(number | null)[]>(() => store.liveReading?.values ?? []);
const usingLive = computed(() => isActual.value && liveValues.value.some((value) => isValid(value)));
const values = computed<(number | null)[]>(() => {
  if (!isActual.value) return primary.value?.values ?? [];
  return usingLive.value ? liveValues.value : (store.reading?.values ?? []);
});

const hasData = computed(() =>
  isActual.value
    ? values.value.some((value) => isValid(value))
    : seriesList.value.some((series) => series.values.some((value) => isValid(value)))
);

const statsLabel = computed(() => {
  if (isActual.value) return { max: '最大压力', avg: '平均压力' };
  const name = primary.value?.algorithm;
  if (!name) return { max: '最大预测', avg: '平均预测' };
  const short = algorithmShort(name);
  return { max: `最大预测 · ${short}`, avg: `平均预测 · ${short}` };
});

const stats = computed(() => {
  const valid = values.value.filter((value): value is number => isValid(value));
  const max = valid.length ? Math.max(...valid) : null;
  const avg = valid.length ? valid.reduce((sum, value) => sum + value, 0) / valid.length : null;
  const over = valid.filter((value) => value >= store.warnMpa).length;
  const overLevel = valid.some((value) => value >= store.dangerMpa) ? 2 : over ? 1 : 0;
  return { max, avg, over, overLevel };
});

/** 当前刀 K（口径见 utils/panelTitle.ts）：live 优先，无 live 用预测目标倒推，最后退回库内末刀 */
const cutNo = computed(() => currentCutNo(store.liveReading, store.prediction, store.reading));

/** 实测面板：跳号且第 K 刀没有数据（K > 库内末刀且没有 live）时，曲线回退画库内末刀 */
const hasDataForCut = computed(() => {
  if (!isActual.value) return true;
  if (usingLive.value) return true;               // 有 live：实时读数就是当前刀的
  return store.reading !== null && store.reading.cut_no === cutNo.value;
});

/** 面板标题：实测「第 K 刀 · 推进 X m」/ 预测「第 K+1 刀 · 推进 X m」；跳号无数据时标题带「暂无数据」 */
const titleText = computed(() =>
  isActual.value
    ? actualPanelTitle(cutNo.value, hasDataForCut.value,
                       currentCutDistance(store.liveReading, store.reading, cutNo.value))
    : predictionPanelTitle(store.prediction)
);

/** 实测面板的副标题：有 live「实时 · hh:mm:ss」；没有 live 画第 K 刀落库那一帧；
 *  跳号无数据时注明“显示的是第 M 刀”。不再出现“采集中”的提法。 */
const subText = computed(() =>
  isActual.value
    ? actualPanelSub(store.liveReading, store.reading, cutNo.value,
                    hasDataForCut.value)
    : ''
);

/** 预测面板的统计卡片：当前预测的目标刀号 */
const targetCutText = computed(() =>
  store.prediction ? `第 ${store.prediction.target_cut} 刀` : '—'
);

/** 预测面板副标题（T5）：基准第 M 刀实测；跨缺口时提示仅供参考；编号推断时带角标 */
const predictionSubText = computed(() => predictionPanelSub(store.prediction));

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

interface LineSpec {
  name: string;
  data: (number | null)[];
  color?: string;
  /** 线型：实线 / 虚线节奏（数组为 dash-gap） */  lineType?: string | number[];
  width?: number;
  /** 对比曲线降低不透明度，高亮最优曲线 */
  opacity?: number;
  area?: boolean;
  /** 最大点只挂在最优曲线上，避免重复 */
  primary?: boolean;
}

/** 预测曲线统一用实线；多算法叠加时靠颜色区分 */
function algorithmLineType(): string {
  return 'solid';
}

function toSeries(spec: LineSpec, index: number) {
  const maxIdx = spec.data.reduce<number>(
    (acc, value, i) => (value !== null && (acc < 0 || value > (spec.data[acc] as number)) ? i : acc),
    -1
  );
  return {
    name: spec.name,
    type: 'line' as const,
    symbol: 'none',
    connectNulls: false,
    data: spec.data,
    z: 10 - index,
    lineStyle: {
      width: spec.width ?? 1.8,
      type: spec.lineType ?? 'solid',
      ...(spec.color ? { color: spec.color } : {}),
      ...(spec.opacity === undefined ? {} : { opacity: spec.opacity })
    },
    itemStyle: spec.color ? { color: spec.color } : undefined,
    // 多曲线时鼠标悬浮某条，其他变淡；图例点击可单独隐藏
    emphasis: { focus: 'series' as const },
    blur: { lineStyle: { opacity: 0.15 } },
    areaStyle: spec.area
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
      !spec.primary || maxIdx < 0
        ? undefined
        : {
          symbolSize: 34,
          label: { fontSize: 9, color: '#fff' },
          data: [{ coord: [maxIdx, spec.data[maxIdx]], value: (spec.data[maxIdx] as number).toFixed(1), name: '最大' }]
        }
  };
}

/** 支架数按当前数据长度确定：实测取读数个数，预测取各算法曲线中最长的一条 */
const supportCount = computed(() =>
  isActual.value
    ? values.value.length
    : Math.max(0, ...seriesList.value.map((series) => series.values.length))
);

/** 整图重建 / 只更新数据的决策：图表结构不变时保留图例勾选与悬浮提示状态 */
const planner = new RenderPlanner();

function renderLine() {
  const count = supportCount.value;
  if (!count || !hasData.value) {
    chart.clear();
    planner.reset();
    return;
  }
  const xs = Array.from({ length: count }, (_, index) => `#${index + 1}`);
  const ticks = labelIndexes(count);
  const specs: LineSpec[] = isActual.value
    ? [{
      name: '实测',
      data: values.value.map((value) => (isValid(value) ? value : null)),
      color: '#4fc3f7',
      lineType: 'solid',
      width: 2.0,
      area: true,
      primary: true
    }]
    : orderedSeries.value.map((series, index) => {
      const isBest = series.algorithm === bestAlgorithm.value;
      return {
        name: series.algorithm,
        data: series.values.map((value) => (isValid(value) ? value : null)),
        color: algorithmColor(series.algorithm, index),
        lineType: algorithmLineType(),
        // 最优曲线加粗、不透明；其余作对比，降低不透明度但仍可读
        width: bestAlgorithm.value ? (isBest ? 3 : 1.6) : (series.algorithm === 'RF_LSTM' ? 2.2 : 2.0),
        opacity: bestAlgorithm.value && !isBest ? 0.45 : 1,
        primary: index === 0
      };
    });

  // 结构键：序列个数/名称/颜色线型、阈值、最优高亮、支架数、最大点是否存在；
  // 键不变时只合并 xAxis 与 series（数据与最大点），其余配置（图例、提示、坐标轴）保持不动。
  const structureKey = JSON.stringify([
    isActual.value, count, specs.map((spec) => [spec.name, spec.color, spec.width, spec.opacity,
      spec.data.some((value) => value !== null)]),
    store.warnMpa, store.dangerMpa, bestAlgorithm.value
  ]);
  if (planner.next(structureKey) === 'data') {
    chart.setOption({
      xAxis: { data: xs },
      series: [...specs.map(toSeries), thresholdSeries(store.warnMpa, store.dangerMpa)]
    }, false);
    return;
  }

  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 38, right: 16, top: 36, bottom: 30 },
    legend: {
      top: 0,
      right: 8,
      // 实测面板只有阈值线一项；预测面板为各算法曲线 + 阈值线
      data: [
        ...(isActual.value ? [] : orderedSeries.value.map((series) => series.algorithm)),
        thresholdLegendItem
      ],
      selected: thresholdToggle.selected(),
      itemWidth: 18,
      itemHeight: 8,
      itemGap: 14,
      textStyle: { color: '#b0bec5', fontSize: 10 },
      inactiveColor: '#546e7a',
      // 最优项单独标记为 ★（最优），其余只显示短名，节省宽度
      formatter: (name: string) => {
        if (name === THRESHOLD_LEGEND) return THRESHOLD_LEGEND_TEXT;
        if (name === bestAlgorithm.value) return `★ ${algorithmShort(name)}（最优）`;
        return algorithmShort(name);
      },
      // 图例悬浮：完整名称 + 版本；最优项加 ★
      tooltip: {
        show: true,
        formatter: (params: { name?: string }) => {
          const name = params?.name ?? '';
          if (name === THRESHOLD_LEGEND) return thresholdLegendTooltip(store.warnMpa, store.dangerMpa);
          const meta = seriesMeta.value[name];
          const title = `${algorithmText(name)}${meta?.version ? ` ${meta.version}` : ''}`;
          const badge = name === bestAlgorithm.value ? '<br>★ 最优' : '';
          return `${title}${badge}`;
        }
      }
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: '#4fc3f7', type: 'dashed' } },
      // 多序列：遍历 params，不能只读 params[0]，否则其余算法曲线会被静默丢掉
      formatter: (params: any | any[]) => {
        const items = Array.isArray(params) ? params : [params];
        if (!items.length) return '';
        const rows = items.map((item) => {
          const meta = seriesMeta.value[item?.seriesName];
          const label = meta ? `${meta.algorithm} ${meta.version}${item?.seriesName === bestAlgorithm.value ? ' ★最优' : ''}` : (item?.seriesName ?? '');
          const text = item?.value === null || item?.value === undefined
            ? '无效'
            : `${Number(item.value).toFixed(1)} MPa`;
          return `${item?.marker ?? ''}${label}: <b>${text}</b>`;
        });
        return `支架 ${items[0]?.axisValue ?? ''}<br>${rows.join('<br>')}`;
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
      // 每 10 个支架一个刻度，首尾强制显示；避免支架数较多时标签挤成一团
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
    series: [...specs.map(toSeries), thresholdSeries(store.warnMpa, store.dangerMpa)]
  });
}

function render() {
  if (!hasData.value) {
    chart.clear();
    // 图表已被清空，下一次有数据时必须整图重建；否则 RenderPlanner 会误判为
    // “结构不变、只更新数据”，在空图上只合并 xAxis/series，导致曲线和坐标轴都不显示。
    planner.reset();
    return;
  }
  renderLine();
}

/** 同一时间窗内的多次推送合并成一次重绘（最后一次一定会画，不会停在过期数据上） */
const throttledRender = createThrottle(render, 250);

watch(
  () => [smoke(), store.warnMpa, store.dangerMpa, store.selectedAlgorithms.join(','), store.algorithms, highlightBest.value],
  () => throttledRender.schedule()
);

/** 仅用于让 watch 依赖到当前面板的数据源，避免把整个 store 作为依赖 */
function smoke() {
  if (!isActual.value) return store.prediction;
  return store.liveReading ?? store.reading;
}

onMounted(() => render());
onUnmounted(() => throttledRender.cancel());
</script>

<style scoped>
/* 实测面板的“实时”角标：与 mode-badge 并排，提示当前曲线来自采集周期而不是已落库的一刀 */
.live-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 9px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.35;
  color: #00e676;
  background: rgba(0, 230, 118, 0.14);
  border: 1px solid rgba(0, 230, 118, 0.5);
  vertical-align: middle;
}

.live-badge::before {
  content: '';
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #00e676;
  box-shadow: 0 0 6px #00e676;
}

/* 预测面板的目标刀号说明 */
.panel-meta {
  flex-shrink: 0;
  margin-bottom: 4px;
  font-size: 10px;
  color: #90caf9;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.chart-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
}

.chart-wrap .module-chart {
  width: 100%;
}

.algo-picker {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  margin-left: 4px;
}

.algo-picker :deep(.el-checkbox) {
  margin-right: 6px;
  height: 20px;
}

/* 深色背景下未勾选复选框的边框加亮，避免和面板底色混在一起 */
.algo-picker :deep(.el-checkbox__inner) {
  background-color: rgba(7, 15, 26, 0.72);
  border-color: #78909c;
}

.algo-picker :deep(.el-checkbox__inner:hover) {
  border-color: #4fc3f7;
}

.algo-picker :deep(.el-checkbox__input.is-checked .el-checkbox__inner) {
  background-color: #1976d2;
  border-color: #64b5f6;
}

.algo-picker :deep(.el-checkbox__input.is-disabled .el-checkbox__inner) {
  border-color: #546e7a;
}

.algo-picker :deep(.el-checkbox__label) {
  font-size: 11px;
  padding-left: 4px;
  color: #90caf9;
}

.algo-picker :deep(.el-checkbox__input.is-checked + .el-checkbox__label) {
  color: #4fc3f7;
}

/* “高亮最优”开关：黄色描边 + 黄字，勾选后整块填充黄底、深色字，和算法勾选明显区分 */
.best-toggle {
  height: 20px;
  margin-right: 0;
  padding: 0 8px;
  box-sizing: border-box;
  border: 1px solid #ffb300;
  border-radius: 10px;
  background: rgba(255, 179, 0, 0.16);
  transition: border-color 0.2s, background 0.2s, box-shadow 0.2s, color 0.2s;
}

.best-toggle:hover,
.best-toggle:focus-within {
  border-color: #ffd54f;
  background: rgba(255, 213, 79, 0.28);
}

.best-toggle.is-checked {
  border-color: #ffd54f;
  background: #ffd54f;
  box-shadow: 0 0 8px rgba(255, 213, 79, 0.55);
}

/* 勾选框在黄色胶囊内保持深色，避免 Element 默认蓝色方块 */
.best-toggle :deep(.el-checkbox__inner) {
  background-color: rgba(7, 15, 26, 0.72);
  border-color: #ffb300;
}

.best-toggle.is-checked :deep(.el-checkbox__inner) {
  background-color: #1a2634;
  border-color: #1a2634;
}

.best-toggle :deep(.el-checkbox__label) {
  font-size: 11px;
  padding-left: 4px;
  color: #ffd54f;
  font-weight: 600;
}

.best-toggle.is-checked :deep(.el-checkbox__input.is-checked + .el-checkbox__label) {
  color: #1a2634;
}
</style>
