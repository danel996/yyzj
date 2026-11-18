<template>
  <el-drawer
    v-model="visible"
    class="screen-drawer history-drawer"
    size="1040px"
    direction="rtl"
    :with-header="false"
    modal-class="screen-drawer-mask"
    :close-on-click-modal="true"
    @opened="handleOpened"
  >
    <div class="history-inner">
      <div class="history-head">
        <div class="history-title">
          历史数据
          <span>按刀号 / 按推进距离</span>
        </div>
      </div>

      <div class="history-row">
        <el-segmented v-model="tab" :options="TAB_OPTIONS" size="small" @change="handleTabChange" />
        <template v-if="tab === 'distance'">
          <span>推进距离</span>
          <el-select
            v-model="cutNo"
            filterable
            placeholder="选择推进距离"
            style="width: 320px"
            :disabled="!cuts.length"
            @change="loadCut"
          >
            <el-option
              v-for="cut in distanceOptions"
              :key="cut.cut_no"
              :label="`${fmt(cut.distance_m, 3)} m · 第 ${cut.cut_no} 刀 · ${cut.cut_time || ''}`"
              :value="cut.cut_no"
            />
          </el-select>
        </template>
        <template v-else>
          <span>刀号</span>
          <el-select v-model="cutNo" filterable style="width: 240px" :disabled="!cuts.length" @change="loadCut">
            <el-option
              v-for="cut in cuts"
              :key="cut.cut_no"
              :label="`第 ${cut.cut_no} 刀 · ${cut.cut_time || ''} · ${cutStatusText(cut.status)}`"
              :value="cut.cut_no"
            />
          </el-select>
        </template>
        <el-button size="small" :disabled="!cutNo" @click="stepCut(1)">上一刀</el-button>
        <el-button size="small" :disabled="!cutNo" @click="stepCut(-1)">下一刀</el-button>
        <el-button size="small" :loading="loading" @click="loadAll">刷新</el-button>
        <el-button size="small" :disabled="!detail" @click="exportCutCsv">导出当前刀 CSV</el-button>
      </div>

      <div v-if="detail" class="history-meta">
        第 {{ detail.cut_no }} 刀 · 推进 {{ fmt(detail.distance_m, 3) }} m · {{ detail.cut_time || '时间未知' }} ·
        {{ cutStatusText(detail.status) }} · 本刀 {{ detail.values.length }} 个支架
      </div>

      <!-- 按刀 / 按推进距离：当前刀各支架的实测/预测/偏差，以及逐刀实测预测曲线 -->
      <div class="history-body">
        <div class="history-toolbar">
          <el-input v-model="supportQuery" placeholder="筛选支架号，如 12 或 1-20" style="width: 220px" clearable />
          <el-select v-model="sortKey" style="width: 150px">
            <el-option label="按支架号" value="support" />
            <el-option label="按实测压力降序" value="actual" />
            <el-option label="按偏差绝对值降序" value="diff" />
          </el-select>
          <el-checkbox v-model="onlyAbnormal">只看异常 / 已忽略</el-checkbox>
          <span class="history-count">{{ supportRows.length }} / {{ supportCount }} 个支架</span>
        </div>
        <el-table :data="supportRows" height="100%" size="small" class="support-table" empty-text="暂无历史数据：请确认服务端已启动，或点击“刷新”重试">
          <el-table-column prop="support" label="支架" width="70" />
          <el-table-column label="实测压力" min-width="120">
            <template #default="{ row }">{{ fmt(row.actual, 1) }} MPa</template>
          </el-table-column>
          <el-table-column
            v-for="column in predictionAlgorithms"
            :key="`p-${column.algorithm}`"
            :label="predictedLabel(column.algorithm)"
            min-width="120"
          >
            <template #default="{ row }">{{ fmt(row.predicted[column.algorithm], 1) }} MPa</template>
          </el-table-column>
          <el-table-column
            v-for="column in predictionAlgorithms"
            :key="`d-${column.algorithm}`"
            :label="diffLabel(column.algorithm)"
            min-width="110"
          >
            <template #default="{ row }">
              {{ row.diff[column.algorithm] === null ? '—' : `${row.diff[column.algorithm] > 0 ? '+' : ''}${fmt(row.diff[column.algorithm], 2)} MPa` }}
            </template>
          </el-table-column>
          <el-table-column label="状态" min-width="100">
            <template #default="{ row }">
              <el-tag :type="row.status === '正常' ? 'success' : row.status === '已忽略' ? 'warning' : 'danger'" size="small">
                {{ row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="历史数据" width="100" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openSupportHistory(row.support)">查看</el-button>
            </template>
          </el-table-column>
        </el-table>

        <!-- 按刀数逐刀浏览：当前刀各支架的实测值与各算法预测曲线 -->
        <div class="cut-chart-head">
          <span>第 {{ detail?.cut_no ?? '-' }} 刀 · 实测与预测曲线</span>
          <el-button size="small" :disabled="!cutNo" @click="stepCut(1)">上一刀</el-button>
          <el-button size="small" :disabled="!cutNo" @click="stepCut(-1)">下一刀</el-button>
          <el-checkbox v-model="showPrediction">显示预测曲线</el-checkbox>
        </div>
        <div ref="cutChartEl" class="cut-chart"></div>
      </div>
    </div>
  </el-drawer>

  <!-- 单支架跨刀实测历史：独立弹窗，不占用当前刀曲线区域 -->
  <el-dialog
    v-model="supportDialog"
    class="screen-dialog support-history-dialog"
    :title="`支架 #${supportNo ?? '-'} 实测历史${supportTrend.length ? `（${supportTrend.length} 刀）` : ''}`"
    width="900px"
    append-to-body
    @opened="drawSupportTrend"
  >
    <div ref="supportChartEl" class="support-history-chart"></div>
    <template #footer>
      <el-button size="small" :disabled="!supportTrend.length" @click="exportSupportCsv">导出曲线数据</el-button>
      <el-button size="small" @click="supportDialog = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { fetchCuts, fetchHistoryCuts, fetchHistorySupport, fetchReviewDetail } from '@/api';
import type { CutDetail, CutSummary, HistorySupportPoint } from '@/api/types';
import { useECharts } from '@/composables/useECharts';
import { CUT_STATUS_TEXT, REVIEW_TAG, HYDRAULIC, algorithmColor, algorithmShort } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure } from '@/utils/format';
import {
  THRESHOLD_LEGEND,
  THRESHOLD_LEGEND_TEXT,
  thresholdLegendItem,
  thresholdLegendTooltip,
  thresholdSeries,
  useThresholdToggle
} from '@/utils/thresholdLegend';

const store = useScreenStore();
const TAB_OPTIONS = [
  { label: '按刀查看', value: 'cut' },
  { label: '按推进距离查看', value: 'distance' }
];

const visible = ref(false);
const tab = ref<'cut' | 'distance'>('cut');
const loading = ref(false);
const cuts = ref<CutSummary[]>([]);
const cutNo = ref<number | null>(null);
const detail = ref<CutDetail | null>(null);
const supportQuery = ref('');
const sortKey = ref<'support' | 'actual' | 'diff'>('support');
const onlyAbnormal = ref(false);
const showPrediction = ref(true);
/** 单支架跨刀实测历史：独立弹窗，不占用下方当前刀曲线区域 */
const supportDialog = ref(false);
const supportNo = ref<number | null>(null);
const supportTrend = ref<HistorySupportPoint[]>([]);
const supportChartEl = ref<HTMLDivElement>();
const supportChart = useECharts(supportChartEl);
const cutChartEl = ref<HTMLDivElement>();
const cutChart = useECharts(cutChartEl);
/** 两张历史图各自的预警/危险线开关：默认隐藏，图例点击后在重绘间保持 */
const supportThreshold = useThresholdToggle(supportChart);
const cutThreshold = useThresholdToggle(cutChart);
const isValid = (value: number | null | undefined) =>
  isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

/** 当前刀实际支架数（以数据长度为准，不写死 172） */
const supportCount = computed(() => detail.value?.values.length ?? store.nSupports);

/** 按推进距离查看：从浅到深列出所有刀，value 仍是刀号 */
const distanceOptions = computed(() =>
  [...cuts.value].sort((a, b) => (a.distance_m ?? 0) - (b.distance_m ?? 0) || a.cut_no - b.cut_no)
);
const cutStatusText = (status: string) => CUT_STATUS_TEXT[status as keyof typeof CUT_STATUS_TEXT] ?? status;
const cutTagType = (status: string) => REVIEW_TAG[status as keyof typeof REVIEW_TAG] ?? 'info';

const supportRows = computed(() => {
  const cut = detail.value;
  if (!cut) return [];
  const bad = new Set(cut.bad_supports ?? []);
  const excluded = new Set(cut.excluded ?? []);
  const query = supportQuery.value.trim();
  const range = parseSupportQuery(query);
  const rows = cut.values.map((value, index) => {
    const support = index + 1;
    const predicted: Record<string, number | null> = {};
    const diff: Record<string, number | null> = {};
    for (const algorithm of predictionAlgorithms.value) {
      const value2 = algorithm.values[index] ?? null;
      predicted[algorithm.algorithm] = value2;
      // 偏差统一为“预测 − 实测”（T13）：正值表示预测偏高
      diff[algorithm.algorithm] = value !== null && value2 !== null
        && Number.isFinite(value) && Number.isFinite(value2)
        ? value2 - value
        : null;
    }
    const primary = predictionAlgorithms.value[0]?.algorithm;
    const status = excluded.has(support) ? '已忽略' : bad.has(support) ? '异常' : '正常';
    return { support, actual: value, predicted, diff, primaryDiff: primary ? diff[primary] : null, status };
  });
  const filtered = rows.filter((row) => {
    if (query && !range.has(row.support) && !String(row.support).includes(query)) return false;
    return !onlyAbnormal.value || row.status !== '正常';
  });
  return filtered.sort((a, b) => {
    if (sortKey.value === 'actual') return (b.actual ?? -1) - (a.actual ?? -1);
    if (sortKey.value === 'diff') return Math.abs(b.primaryDiff ?? -1) - Math.abs(a.primaryDiff ?? -1);
    return a.support - b.support;
  });
});

/** 历史抽屉的预测列跟随全局算法选择；旧服务端只有 predicted_values 时按主算法展示 */
const predictionAlgorithms = computed<{ algorithm: string; values: (number | null)[] }[]>(() => {
  const cut = detail.value;
  if (!cut) return [];
  const map = cut.predicted_algorithms ?? {};
  const names = Object.keys(map);
  if (!names.length) {
    return cut.predicted_values ? [{ algorithm: 'RF_LSTM', values: cut.predicted_values }] : [];
  }
  const picked = store.selectedAlgorithms.filter((name) => names.includes(name));
  if (picked.length) return picked.map((name) => ({ algorithm: name, values: map[name] ?? [] }));
  // 用户明确选择但这一刀没有对应算法的预测时不展示别的算法（与面板口径一致）
  if (store.selectedAlgorithms.length) return [];
  return names.slice(0, 1).map((name) => ({ algorithm: name, values: map[name] ?? [] }));
});

const multipleAlgorithms = computed(() => predictionAlgorithms.value.length > 1);
const predictedLabel = (algorithm: string) =>
  multipleAlgorithms.value ? `预测 ${algorithmShort(algorithm)}` : '预测压力';
const diffLabel = (algorithm: string) =>
  multipleAlgorithms.value ? `偏差 ${algorithmShort(algorithm)}` : '偏差';

/** 支持 “12” 和 “1-20” 两种输入 */
function parseSupportQuery(text: string): Set<number> {
  const out = new Set<number>();
  const match = text.match(/^(\d+)\s*-\s*(\d+)$/);
  if (match) {
    const from = Math.max(1, Number(match[1]));
    const to = Math.min(supportCount.value, Number(match[2]));
    for (let n = from; n <= to; n += 1) out.add(n);
  }
  return out;
}

async function loadAll() {
  loading.value = true;
  try {
    try {
      cuts.value = await fetchHistoryCuts();
    } catch {
      // 旧服务端尚未包含 /history/cuts：退回 /cuts（返回体带 values，但对选择列表无影响）
      cuts.value = await fetchCuts(20000);
    }
    if (!cuts.value.length) {
      cutNo.value = null;
      detail.value = null;
      return;
    }
    const next = cutNo.value && cuts.value.some((cut) => cut.cut_no === cutNo.value)
      ? cutNo.value
      : cuts.value[0].cut_no;
    cutNo.value = next;
    await loadCut(next);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '历史数据加载失败');
  } finally {
    loading.value = false;
  }
}

async function loadCut(value: number | null | undefined = cutNo.value) {
  if (!value) return;
  try {
    detail.value = await fetchReviewDetail(value);
    cutNo.value = value;
    await nextTick();
    cutChart.resize();
    drawCutChart();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '本刀详情加载失败');
  }
}

/** delta=1 查看更早一刀，delta=-1 查看更新一刀；cuts 为最新在前。
 *  向后浏览已到列表末尾时重新拉取，确保能追到服务端当前最新的一刀。 */
async function stepCut(delta: number) {
  const index = cuts.value.findIndex((cut) => cut.cut_no === cutNo.value);
  const next = cuts.value[index + delta];
  if (next) {
    await loadCut(next.cut_no);
    return;
  }
  if (delta < 0) {
    const before = cuts.value[0]?.cut_no ?? 0;
    await loadAll();
    if ((cuts.value[0]?.cut_no ?? 0) > before) await loadCut(cuts.value[0].cut_no);
  }
}

/** 历史图通用图例：曲线项 + 预警/危险线开关 */
function thresholdAwareLegend(names: string[], selected: Record<string, boolean>) {
  return {
    top: 0,
    right: 8,
    itemWidth: 18,
    itemHeight: 8,
    textStyle: { color: '#b0bec5', fontSize: 10 },
    inactiveColor: '#546e7a',
    data: [...names, thresholdLegendItem],
    selected,
    formatter: (name: string) => (name === THRESHOLD_LEGEND ? THRESHOLD_LEGEND_TEXT : name),
    tooltip: {
      show: true,
      formatter: (params: { name?: string }) =>
        params?.name === THRESHOLD_LEGEND ? thresholdLegendTooltip(store.warnMpa, store.dangerMpa) : (params?.name ?? '')
    }
  };
}

/** 当前刀各支架实测 + 各算法预测曲线；随「上一刀 / 下一刀」逐刀刷新 */
function drawCutChart() {
  const cut = detail.value;
  if (!cut?.values?.length) {
    cutChart.clear();
    return;
  }
  const values = cut.values;
  const count = values.length;
  const valid = values.filter((value): value is number => isValid(value));
  const yMax = Math.max(60, Math.ceil((Math.max(0, ...valid) || 60) / 5) * 5);
  const series: any[] = [
    {
      name: '实测',
      type: 'line',
      symbol: 'none',
      connectNulls: false,
      data: values.map((value) => (isValid(value) ? value : null)),
      lineStyle: { width: 1.8, color: '#4fc3f7' },
      areaStyle: { color: 'rgba(79,195,247,0.12)' }
    }
  ];
  if (showPrediction.value) {
    predictionAlgorithms.value.forEach((algorithm, index) => {
      series.push({
        name: `预测 ${algorithmShort(algorithm.algorithm)}`,
        type: 'line',
        symbol: 'none',
        connectNulls: false,
        data: Array.from({ length: count }, (_, i) => {
          const value = algorithm.values[i];
          return isValid(value) ? value : null;
        }),
        lineStyle: { width: 1.6, color: algorithmColor(algorithm.algorithm, index), type: index === 0 ? [10, 4] : [3, 3] }
      });
    });
  }
  series.push(thresholdSeries(store.warnMpa, store.dangerMpa));
  cutChart.setOption(
    {
      backgroundColor: 'transparent',
      grid: { left: 44, right: 16, top: 28, bottom: 28 },
      legend: thresholdAwareLegend(
        series.filter((item) => item.name !== THRESHOLD_LEGEND).map((item) => item.name),
        cutThreshold.selected()
      ),
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: '#4fc3f7', type: 'dashed' } },
        formatter: (params: any | any[]) => {
          const items = Array.isArray(params) ? params : [params];
          if (!items.length) return '';
          const rows = items.map((item) => {
            const text = item?.value === null || item?.value === undefined ? '无效' : `${Number(item.value).toFixed(1)} MPa`;
            return `${item?.marker ?? ''}${item?.seriesName ?? ''}: <b>${text}</b>`;
          });
          return `第 ${cut.cut_no} 刀<br>支架 ${items[0]?.axisValue ?? ''}<br>${rows.join('<br>')}`;
        }
      },
      xAxis: {
        type: 'category',
        name: '支架号',
        data: Array.from({ length: count }, (_, index) => `#${index + 1}`),
        nameTextStyle: { color: '#90caf9', fontSize: 9 },
        axisLabel: {
          color: '#90caf9',
          fontSize: 9,
          interval: (index: number) => index % 10 === 0 || index === count - 1,
          formatter: (value: string) => value.replace('#', '')
        },
        axisLine: { lineStyle: { color: '#3a6ea5' } }
      },
      yAxis: {
        type: 'value',
        name: 'MPa',
        min: 0,
        max: yMax,
        nameTextStyle: { color: '#90caf9', fontSize: 9 },
        axisLabel: { color: '#90caf9', fontSize: 9 },
        axisLine: { show: true, lineStyle: { color: '#3a6ea5', width: 1 } },
        splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
      },
      series
    },
    true
  );
}

/** 单支架跨刀实测历史曲线：x=刀号，y=MPa，保留当前预警/危险阈值（弹窗内独立图表） */
function drawSupportTrend() {
  const points = supportTrend.value;
  if (!points.length) {
    supportChart.clear();
    return;
  }
  const valid = points.map((point) => point.value).filter((value): value is number => isValid(value));
  const yMax = Math.max(60, Math.ceil((Math.max(0, ...valid) || 60) / 5) * 5);
  supportChart.setOption(
    {
      backgroundColor: 'transparent',
      grid: { left: 44, right: 16, top: 28, bottom: 30 },
      legend: thresholdAwareLegend([`支架 #${supportNo.value}`], supportThreshold.selected()),
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: '#4fc3f7', type: 'dashed' } },
        formatter: (params: any[]) => {
          const item = params[0];
          const point = points[item?.dataIndex ?? -1];
          if (!point) return '';
          return `第 ${point.cut_no} 刀<br>${point.cut_time || '时间未知'}<br>` +
            `推进 ${fmt(point.distance_m, 3)} m<br>实测: <b>${fmt(point.value, 1)} MPa</b>`;
        }
      },
      xAxis: {
        type: 'value',
        name: '刀号',
        min: points[0].cut_no,
        max: points[points.length - 1].cut_no,
        nameTextStyle: { color: '#90caf9', fontSize: 9 },
        axisLabel: { color: '#90caf9', fontSize: 9 },
        axisLine: { lineStyle: { color: '#3a6ea5' } },
        splitLine: { show: false }
      },
      yAxis: {
        type: 'value',
        name: 'MPa',
        min: 0,
        max: yMax,
        nameTextStyle: { color: '#90caf9', fontSize: 9 },
        axisLabel: { color: '#90caf9', fontSize: 9 },
        axisLine: { show: true, lineStyle: { color: '#3a6ea5', width: 1 } },
        splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
      },
      series: [
        {
          name: `支架 #${supportNo.value}`,
          type: 'line',
          symbol: 'none',
          connectNulls: false,
          data: points.map((point) => [point.cut_no, point.value]),
          lineStyle: { width: 1.6, color: '#4fc3f7' },
          areaStyle: { color: 'rgba(79,195,247,0.12)' }
        },
        thresholdSeries(store.warnMpa, store.dangerMpa)
      ]
    },
    true
  );
}

/** 查看单个支架的跨刀实测历史：独立弹窗，不占用下方当前刀曲线 */
async function openSupportHistory(support: number) {
  supportNo.value = support;
  supportTrend.value = [];
  supportDialog.value = true;
  try {
    const result = await fetchHistorySupport(support);
    supportTrend.value = result.items;
    await nextTick();
    supportChart.resize();
    drawSupportTrend();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '支架历史加载失败');
  }
}

/** 导出弹窗中当前支架的跨刀实测数据 */
function exportSupportCsv() {
  if (!supportTrend.value.length) return;
  const rows: (string | number)[][] = [['刀号', '推进(m)', '进刀时间', '实测压力(MPa)']];
  supportTrend.value.forEach((point) => rows.push([
    String(point.cut_no),
    point.distance_m === null || point.distance_m === undefined ? '' : String(point.distance_m),
    point.cut_time ?? '',
    point.value ?? ''
  ]));
  downloadCsv(`${store.faceId || 'face'}_support_${supportNo.value}_history.csv`, rows);
}

function handleTabChange() {
  // 按推进距离与按刀共用同一张支架表和曲线，仅确保当前刀已加载
  if (tab.value === 'distance' && !detail.value && cutNo.value) void loadCut(cutNo.value);
  else nextTick(() => {
    cutChart.resize();
    drawCutChart();
  });
}

async function handleOpened() {
  await nextTick();
  cutChart.resize();
  drawCutChart();
}

function open() {
  visible.value = true;
  void loadAll();
}

function close() {
  visible.value = false;
}

function downloadCsv(name: string, rows: (string | number)[][]) {
  const csv = rows.map((row) => row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(',')).join('\r\n');
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function exportCutCsv() {
  if (!detail.value) return;
  const algorithms = predictionAlgorithms.value;
  const header = ['支架', '实测压力(MPa)'];
  algorithms.forEach((a) => header.push(`预测_${a.algorithm}(MPa)`, `偏差_${a.algorithm}(MPa)`));
  header.push('状态');
  const rows: (string | number)[][] = [header];
  supportRows.value.forEach((row) => {
    const line: (string | number)[] = [String(row.support), row.actual ?? ''];
    algorithms.forEach((a) => {
      line.push(row.predicted[a.algorithm] ?? '', row.diff[a.algorithm] ?? '');
    });
    line.push(row.status);
    rows.push(line);
  });
  downloadCsv(`${store.faceId || 'face'}_cut_${detail.value.cut_no}.csv`, rows);
}

watch(
  [detail, showPrediction, () => store.selectedAlgorithms.join(',')],
  () => nextTick(() => {
    cutChart.resize();
    drawCutChart();
  })
);

// 切换工作面（T12）：重新加载新面的列表、清空详情与已选刀号，不残留旧面数据
watch(
  () => store.faceId,
  () => {
    cuts.value = [];
    cutNo.value = null;
    detail.value = null;
    supportTrend.value = [];
    supportNo.value = null;
    if (visible.value) void loadAll();
  }
);

defineExpose({ open, close });
</script>

<style scoped>
.history-inner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  min-height: 0;
}

.history-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}

.history-title {
  font-size: 15px;
  color: #4fc3f7;
  letter-spacing: 1px;
}

.history-title span {
  margin-left: 10px;
  font-size: 10px;
  color: #90caf9;
  letter-spacing: 0;
}

.history-row,
.history-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #90caf9;
  flex-shrink: 0;
}

.history-meta {
  font-size: 11px;
  color: #90caf9;
  flex-shrink: 0;
}

.history-count {
  font-size: 11px;
  color: #5f7f9e;
}

.history-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.support-table {
  flex: 2;
  min-height: 0;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}

.cut-chart-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  font-size: 11px;
  color: #90caf9;
}

.cut-chart {
  flex: 1;
  min-height: 150px;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}

.support-history-chart {
  width: 100%;
  height: 380px;
}
</style>
