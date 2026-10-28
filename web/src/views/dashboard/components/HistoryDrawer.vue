<template>
  <el-drawer
    v-model="visible"
    class="screen-drawer history-drawer"
    size="1040px"
    direction="rtl"
    :with-header="false"
    :modal="false"
    :close-on-click-modal="false"
    @opened="handleOpened"
  >
    <div class="history-inner">
      <div class="history-head">
        <div class="history-title">
          历史数据
          <span>按刀号 / 按支架 / 按推进距离</span>
        </div>
        <el-button size="small" aria-label="关闭" @click="close">✕</el-button>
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

      <!-- 按刀 / 按推进距离：172 个支架的实测/预测/偏差 -->
      <div v-show="tab === 'cut' || tab === 'distance'" class="history-body">
        <div class="history-toolbar">
          <el-input v-model="supportQuery" placeholder="筛选支架号，如 12 或 1-20" style="width: 220px" clearable />
          <el-select v-model="sortKey" style="width: 150px">
            <el-option label="按支架号" value="support" />
            <el-option label="按实测压力降序" value="actual" />
            <el-option label="按偏差绝对值降序" value="diff" />
          </el-select>
          <el-checkbox v-model="onlyAbnormal">只看异常 / 已忽略</el-checkbox>
          <span class="history-count">{{ supportRows.length }} / {{ store.nSupports }} 个支架</span>
        </div>
        <el-table :data="supportRows" height="100%" size="small" class="support-table" empty-text="暂无历史数据：请确认服务端已启动，或点击“刷新”重试">
          <el-table-column prop="support" label="支架" width="70" />
          <el-table-column label="实测压力" min-width="120">
            <template #default="{ row }">{{ fmt(row.actual, 1) }} MPa</template>
          </el-table-column>
          <el-table-column label="预测压力" min-width="120">
            <template #default="{ row }">{{ fmt(row.predicted, 1) }} MPa</template>
          </el-table-column>
          <el-table-column label="偏差" min-width="110">
            <template #default="{ row }">{{ row.diff === null ? '—' : `${row.diff > 0 ? '+' : ''}${fmt(row.diff, 2)} MPa` }}</template>
          </el-table-column>
          <el-table-column label="状态" min-width="100">
            <template #default="{ row }">
              <el-tag :type="row.status === '正常' ? 'success' : row.status === '已忽略' ? 'warning' : 'danger'" size="small">
                {{ row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" min-width="100">
            <template #default="{ row }">
              <el-button link type="primary" @click="viewSupportTrend(row.support)">看历史</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 按支架：单支架跨刀历史曲线 -->
      <div v-show="tab === 'support'" class="history-body">
        <div class="history-toolbar">
          <span>支架</span>
          <el-select v-model="supportNo" filterable style="width: 140px" @change="loadSupportTrend">
            <el-option v-for="n in supportOptions" :key="n" :label="`#${n}`" :value="n" />
          </el-select>
          <span>显示刀号</span>
          <el-slider
            v-model="cutRange"
            range
            :min="minCut"
            :max="Math.max(minCut + 1, maxCut)"
            :disabled="trend.length < 2"
            style="width: 320px"
            @change="drawTrend"
          />
          <span class="history-count">{{ filteredTrend.length }} 刀</span>
          <el-button size="small" :disabled="!trend.length" @click="exportSupportCsv">导出支架 CSV</el-button>
        </div>
        <div ref="trendEl" class="trend-chart"></div>
        <div class="history-meta">
          支架 #{{ supportNo }} · 历史实测压力曲线；黄色/红色虚线为当前预警/危险阈值。
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { fetchCuts, fetchHistoryCuts, fetchHistorySupport, fetchReviewDetail } from '@/api';
import type { CutDetail, CutSummary, HistorySupportPoint } from '@/api/types';
import { useECharts } from '@/composables/useECharts';
import { CUT_STATUS_TEXT, REVIEW_TAG } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt } from '@/utils/format';

const store = useScreenStore();
const TAB_OPTIONS = [
  { label: '按刀查看', value: 'cut' },
  { label: '按支架查看', value: 'support' },
  { label: '按推进距离查看', value: 'distance' }
];

const visible = ref(false);
const tab = ref<'cut' | 'support' | 'distance'>('cut');
const loading = ref(false);
const cuts = ref<CutSummary[]>([]);
const cutNo = ref<number | null>(null);
const detail = ref<CutDetail | null>(null);
const supportQuery = ref('');
const sortKey = ref<'support' | 'actual' | 'diff'>('support');
const onlyAbnormal = ref(false);
const supportNo = ref(1);
const trend = ref<HistorySupportPoint[]>([]);
const cutRange = ref<[number, number]>([0, 0]);
const trendEl = ref<HTMLDivElement>();
const chart = useECharts(trendEl);

const supportOptions = computed(() => Array.from({ length: store.nSupports }, (_, index) => index + 1));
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
    const predicted = cut.predicted_values?.[index] ?? null;
    const diff = value !== null && predicted !== null && Number.isFinite(value) && Number.isFinite(predicted)
      ? value - predicted
      : null;
    const status = excluded.has(support) ? '已忽略' : bad.has(support) ? '异常' : '正常';
    return { support, actual: value, predicted, diff, status };
  });
  const filtered = rows.filter((row) => {
    if (query && !range.has(row.support) && !String(row.support).includes(query)) return false;
    return !onlyAbnormal.value || row.status !== '正常';
  });
  return filtered.sort((a, b) => {
    if (sortKey.value === 'actual') return (b.actual ?? -1) - (a.actual ?? -1);
    if (sortKey.value === 'diff') return Math.abs(b.diff ?? -1) - Math.abs(a.diff ?? -1);
    return a.support - b.support;
  });
});

const minCut = computed(() => (trend.value.length ? trend.value[0].cut_no : 0));
const maxCut = computed(() => (trend.value.length ? trend.value[trend.value.length - 1].cut_no : 1));
const filteredTrend = computed(() =>
  trend.value.filter((point) => point.cut_no >= cutRange.value[0] && point.cut_no <= cutRange.value[1])
);

/** 支持 “12” 和 “1-20” 两种输入 */
function parseSupportQuery(text: string): Set<number> {
  const out = new Set<number>();
  const match = text.match(/^(\d+)\s*-\s*(\d+)$/);
  if (match) {
    const from = Math.max(1, Number(match[1]));
    const to = Math.min(store.nSupports, Number(match[2]));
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
      cuts.value = await fetchCuts(2000);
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
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '本刀详情加载失败');
  }
}

/** delta=1 查看更早一刀，delta=-1 查看更新一刀；cuts 为最新在前 */
function stepCut(delta: number) {
  const index = cuts.value.findIndex((cut) => cut.cut_no === cutNo.value);
  const next = cuts.value[index + delta];
  if (next) void loadCut(next.cut_no);
}

async function loadSupportTrend() {
  try {
    const result = await fetchHistorySupport(supportNo.value);
    trend.value = result.items;
    if (trend.value.length) {
      cutRange.value = [trend.value[0].cut_no, trend.value[trend.value.length - 1].cut_no];
    }
    tab.value = 'support';
    await nextTick();
    chart.resize();
    drawTrend();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '支架历史加载失败');
  }
}

function viewSupportTrend(support: number) {
  supportNo.value = support;
  void loadSupportTrend();
}

function drawTrend() {
  if (!trend.value.length) {
    chart.clear();
    return;
  }
  const points = filteredTrend.value;
  chart.setOption(
    {
      backgroundColor: 'transparent',
      grid: { left: 50, right: 20, top: 30, bottom: 34 },
      tooltip: {
        trigger: 'axis',
        formatter: (params: any[]) => {
          const item = params[0];
          const raw = item?.data as [number, number] | undefined;
          if (!raw) return '';
          return `第 ${raw[0]} 刀<br>支架 #${supportNo.value}: <b>${raw[1].toFixed(1)} MPa</b>`;
        }
      },
      xAxis: {
        type: 'value',
        name: '刀号',
        min: cutRange.value[0],
        max: cutRange.value[1],
        nameTextStyle: { color: '#90caf9', fontSize: 9 },
        axisLabel: { color: '#90caf9', fontSize: 9 },
        axisLine: { lineStyle: { color: '#3a6ea5' } }
      },
      yAxis: {
        type: 'value',
        name: 'MPa',
        min: 0,
        max: Math.max(60, Math.ceil((Math.max(...trend.value.map((point) => point.value ?? 0)) || 60) / 5) * 5),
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
          data: points.map((point) => [point.cut_no, point.value]),
          lineStyle: { width: 1.5, color: '#4fc3f7' },
          areaStyle: { color: 'rgba(79,195,247,0.12)' },
          markLine: {
            silent: true,
            symbol: 'none',
            label: { fontSize: 9 },
            data: [
              { yAxis: store.warnMpa, lineStyle: { color: '#ff9100', type: 'dashed' }, label: { color: '#ff9100', position: 'insideEndBottom', padding: [1, 3], formatter: `预警 ${store.warnMpa}` } },
              { yAxis: store.dangerMpa, lineStyle: { color: '#ff1744', type: 'dashed' }, label: { color: '#ff1744', position: 'insideEndTop', padding: [1, 3], formatter: `危险 ${store.dangerMpa}` } }
            ]
          }
        }
      ]
    },
    true
  );
}

function handleTabChange() {
  if (tab.value === 'support') {
    if (!trend.value.length) void loadSupportTrend();
    else nextTick(() => {
      chart.resize();
      drawTrend();
    });
    return;
  }
  // 按推进距离与按刀共用同一张支架表，仅确保当前刀已加载
  if (tab.value === 'distance' && !detail.value && cutNo.value) void loadCut(cutNo.value);
}

async function handleOpened() {
  await nextTick();
  if (tab.value === 'support') {
    chart.resize();
    drawTrend();
  }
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
  const rows: (string | number)[][] = [['支架', '实测压力(MPa)', '预测压力(MPa)', '偏差(MPa)', '状态']];
  supportRows.value.forEach((row) => rows.push([
    String(row.support), row.actual ?? '', row.predicted ?? '', row.diff ?? '', row.status
  ]));
  downloadCsv(`40109_cut_${detail.value.cut_no}.csv`, rows);
}

function exportSupportCsv() {
  const rows: (string | number)[][] = [['刀号', '推进(m)', '进刀时间', '实测压力(MPa)']];
  filteredTrend.value.forEach((point) => rows.push([
    String(point.cut_no), String(point.distance_m ?? ''), point.cut_time ?? '', point.value ?? ''
  ]));
  downloadCsv(`40109_support_${supportNo.value}.csv`, rows);
}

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
  flex: 1;
  min-height: 0;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}

.trend-chart {
  flex: 1;
  min-height: 0;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}
</style>
