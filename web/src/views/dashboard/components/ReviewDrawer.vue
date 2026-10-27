<template>
  <el-drawer
    v-model="visible"
    class="screen-drawer"
    size="720px"
    direction="rtl"
    :with-header="false"
    :modal="false"
    :close-on-click-modal="false"
    @opened="handleOpened"
    @closed="handleClosed"
  >
    <div
      class="drawer-inner"
      @mousemove="resetIdle"
      @keydown="resetIdle"
      @click="resetIdle"
      @touchstart.passive="resetIdle"
      @wheel.passive="resetIdle"
    >
      <div class="drawer-head">
        <el-segmented v-model="tab" :options="TAB_OPTIONS" size="small" class="drawer-tabs" @change="handleTabChange" />
        <el-button size="small" aria-label="关闭" @click="close">✕</el-button>
      </div>

      <!-- ===== 数据审核 ===== -->
      <div v-show="tab === 'review'" class="drawer-body">
        <div class="drawer-row">
          <span>审核模式</span>
          <el-select v-model="form.review_mode" style="width: 220px" @change="handleReviewModeChange">
            <el-option v-for="(label, value) in REVIEW_MODE_TEXT" :key="value" :label="label" :value="value" />
          </el-select>
          <span>列表</span>
          <el-select v-model="filter" style="width: 110px" @change="handleFilterChange">
            <el-option label="待处理" value="pending" />
            <el-option label="已作废" value="rejected" />
            <el-option label="已确认/放行" value="approved" />
          </el-select>
          <el-button
            v-if="filter === 'pending' && !store.pendingCount"
            link
            type="primary"
            @click="showApproved"
          >
            查看已确认/放行数据
          </el-button>
        </div>

        <div class="drawer-row">
          <span>已选 {{ selection.length }} 条</span>
          <el-button type="success" plain :disabled="!selection.length" @click="handleBatchSelected('approve')">批量确认</el-button>
          <el-button type="danger" plain :disabled="!selection.length" @click="handleBatchSelected('reject')">批量作废</el-button>
          <el-button type="success" plain :disabled="!store.pendingCount" @click="handleBatchApprove">全部确认</el-button>
          <el-button type="danger" plain :disabled="!store.pendingCount" @click="handleBatchRejectAll">全部作废</el-button>
        </div>

        <div class="drawer-list">
          <el-table
            ref="tableRef"
            :data="rows"
            height="220"
            size="small"
            highlight-current-row
            row-key="cut_no"
            :current-row-key="selected?.cut_no"
            :empty-text="emptyText"
            @row-click="handleRowClick"
            @selection-change="handleSelectionChange"
          >
            <el-table-column type="selection" width="36" />
            <el-table-column prop="cut_no" label="刀号" width="50" />
            <el-table-column label="推进(m)" width="66">
              <template #default="{ row }">{{ fmt(row.distance_m, 1) }}</template>
            </el-table-column>
            <el-table-column prop="cut_time" label="进刀时间" width="128" />
            <el-table-column label="状态" width="72">
              <template #default="{ row }">
                <el-tag :type="reviewTagType(row.status)" size="small">{{ cutStatusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="待处理原因" width="96">
              <template #default="{ row }">
                <el-tag
                  v-if="row.status === 'pending' && row.review_reason"
                  :type="reviewReasonTagType(row.review_reason)"
                  size="small"
                >
                  {{ reviewReasonText(row.review_reason) }}
                </el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column label="数据情况" width="160">
              <template #default="{ row }">{{ issueSummary(row) }}</template>
            </el-table-column>
            <el-table-column label="已忽略支架">
              <template #default="{ row }">
                <span :title="ignoredTitle(row)">{{ ignoredText(row) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="drawer-row">{{ detailInfo || '选择一刀查看详情；点击曲线上的点可忽略/恢复该支架' }}</div>
        <div ref="detailEl" class="detail-chart"></div>

        <div class="drawer-row">
          <span>忽略支架</span>
          <el-input v-model="excludeText" placeholder="如 12,35,100" aria-label="忽略支架号" style="width: 180px" @change="applyExcludeInput" />
          <el-button type="warning" plain :disabled="!selected" @click="excludeBadSupports">忽略异常支架</el-button>
          <span class="qc-hint">{{ excludedHint }}</span>
        </div>
        <div class="drawer-row">
          <span>作废说明</span>
          <el-input v-model="reason" placeholder="作废时必填" aria-label="作废说明" style="width: 200px" />
          <el-button type="success" :disabled="!canReview" @click="handleReview('approve')">确认</el-button>
          <el-button type="danger" :disabled="!canReview" @click="handleReview('reject')">作废</el-button>
        </div>
      </div>

      <!-- ===== 模型管理 ===== -->
      <div v-show="tab === 'models'" class="drawer-body">        <div class="drawer-row">
          <span>新模型通过对比后自动上线</span>
          <el-switch v-model="form.auto_promote" @change="handleAutoPromoteChange" />
          <span>每</span>
          <el-input-number
            v-model="form.train_every_n_cuts"
            :min="1"
            :max="1000"
            controls-position="right"
            style="width: 100px"
          />
          <span>刀自动训练</span>
        </div>
        <div class="drawer-row">
          <span>预警</span>
          <el-input-number
            v-model="form.warn_mpa"
            :step="0.5"
            :precision="1"
            controls-position="right"
            style="width: 100px"
          />
          <span>MPa</span>
          <span>危险</span>
          <el-input-number
            v-model="form.danger_mpa"
            :step="0.5"
            :precision="1"
            controls-position="right"
            style="width: 100px"
          />
          <span>MPa</span>
          <el-button type="success" plain @click="handleSaveSettings">保存设置</el-button>
        </div>
        <div class="drawer-row">
          <el-button @click="handleTrain('finetune')">立即增量训练</el-button>
          <el-button @click="handleTrain('full')">立即全量训练</el-button>
          <span class="train-state">{{ trainState }}</span>
        </div>

        <div class="drawer-list">
          <el-table :data="models" height="420" size="small" empty-text="暂无版本">
            <el-table-column prop="version" label="版本" width="60" />
            <el-table-column label="状态" width="66">
              <template #default="{ row }">
                <el-tag :type="modelTagType(row.status)" size="small">{{ modelStatusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="方式" width="54">
              <template #default="{ row }">{{ trainModeText(row.mode) }}</template>
            </el-table-column>
            <el-table-column label="训练刀号" width="80">
              <template #default="{ row }">{{ row.train_from_cut }}–{{ row.train_to_cut }}</template>
            </el-table-column>
            <el-table-column label="验证MAE" width="72">
              <template #default="{ row }">{{ fmt(row.metrics?.holdout_mae) }}</template>
            </el-table-column>
            <el-table-column label="原版本MAE" width="82">
              <template #default="{ row }">{{ fmt(row.metrics?.champion_mae) }}</template>
            </el-table-column>
            <el-table-column label="基线MAE" width="72">
              <template #default="{ row }">{{ fmt(row.metrics?.baseline_mae) }}</template>
            </el-table-column>
            <el-table-column label="数据" width="58">
              <template #default="{ row }">{{ row.includes_sim ? '含仿真' : '真实' }}</template>
            </el-table-column>
            <el-table-column label="时间" width="86">
              <template #default="{ row }">{{ (row.created_at || '').slice(5, 16) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="54">
              <template #default="{ row }">
                <el-button
                  v-if="row.status === 'candidate' || row.status === 'archived'"
                  link
                  type="primary"
                  @click="handleActivate(row.version)"
                >
                  上线
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>

      <!-- ===== 预警信息（原右侧面板，合并到审核抽屉） ===== -->
      <div v-show="tab === 'alerts'" class="drawer-body">
        <div class="drawer-row">
          <span>服务端推送，最近 {{ alerts.length }} 条</span>
          <span class="qc-hint">压力阈值与数据异常告警都在这里；右侧不再单独占一列。</span>
        </div>
        <div class="alert-panel drawer-alerts">
          <div v-if="!alerts.length" class="alert-empty">暂无告警</div>
          <div v-for="(item, index) in alerts" :key="`${item.time}-${index}`" class="alert-item" :class="LEVEL_CLASS[item.level]">
            <span class="alert-time">{{ item.time }}</span>{{ item.msg }}
          </div>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus';
import * as echarts from 'echarts';
import {
  activateModel,
  approveCut,
  batchApprove,
  batchReject,
  fetchModels,
  fetchReviewCuts,
  fetchReviewDetail,
  fetchTrainRequests,
  rejectCut,
  requestTrain
} from '@/api';
import type { CutDetail, CutSummary, ModelStatus, ModelVersion, ReviewMode, ReviewStatus, Settings, TrainMode, TrainRequest } from '@/api/types';
import { DRAWER_IDLE_MS } from '@/config';
import { CUT_STATUS_TEXT, ISSUE_TEXT, LEVEL_CLASS, MODEL_STATUS_TEXT, MODEL_TAG, REVIEW_MODE_TEXT, REVIEW_REASON_TAG, REVIEW_REASON_TEXT, REVIEW_TAG, TRAIN_MODE_TEXT } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, parseSupportList } from '@/utils/format';

/**
 * 审核 / 模型管理抽屉。
 *
 * 术语以 docs/界面术语表.md 为准：数据检查、待处理、已确认、自动放行、已作废、忽略支架。
 * - 关闭抽屉（含 60s 无操作）自动收起；
 * - 审核模式下可忽略/恢复支架，点击曲线上的点可切换忽略状态；
 * - 模型可查看指标并上线候选/历史版本。
 */
const store = useScreenStore();

const TAB_OPTIONS = [
  { label: '数据审核', value: 'review' },
  { label: '模型管理', value: 'models' },
  { label: '预警信息', value: 'alerts' }
];

const visible = ref(false);
const tab = ref('review');
const filter = ref('pending');
const rows = ref<CutSummary[]>([]);
const selection = ref<CutSummary[]>([]);
/** 与 Element Plus 表格的选择状态分开保存：列表刷新时用它恢复勾选 */
const selectedCutNos = ref<Set<number>>(new Set());
const tableRef = ref<{ clearSelection: () => void; toggleRowSelection: (row: CutSummary, selected?: boolean) => void }>();
const selected = ref<CutDetail | null>(null);
const exclude = ref<number[]>([]);
const excludeText = ref('');
const reason = ref('');
const detailInfo = ref('');
const models = ref<ModelVersion[]>([]);
const lastRequest = ref<TrainRequest | null>(null);
const detailEl = ref<HTMLDivElement>();
const form = reactive<Settings>({ ...store.settings });
const alerts = computed(() => store.alerts.slice(0, 50));

const canReview = computed(() => selected.value !== null);

const emptyText = computed(() => {
  if (filter.value === 'pending') {
    return store.pendingCount ? '暂无记录' : '暂无待处理数据：数据正常的刀会自动放行';
  }
  if (filter.value === 'rejected') return '暂无已作废记录';
  return '暂无已确认/放行记录';
});

const excludedHint = computed(() => {
  const n = selected.value?.excluded?.length ?? 0;
  return n
    ? `系统已自动忽略 ${n} 个支架（黄色菱形）；点击曲线上的点可恢复`
    : '点击曲线上的点可手动忽略/恢复支架';
});

/** 只有数据异常类原因才适合自动填入作废说明；抽检/模型类原因由审核人员自行填写 */
const DATA_REASON_KEYS = new Set(['invalid', 'over_range', 'order', 'shape', 'excluded', 'blocked', 'excluded_ratio']);
const isDataReason = (reason?: string | null) => Boolean(reason && DATA_REASON_KEYS.has(reason));

/** 表格里的状态是字符串，统一在这里收窄成标签配色 */
const reviewTagType = (status: string) => REVIEW_TAG[status as ReviewStatus] ?? 'info';
const modelTagType = (status: string) => MODEL_TAG[status as ModelStatus] ?? 'info';
const cutStatusText = (status: string) => CUT_STATUS_TEXT[status as ReviewStatus] ?? status;
const modelStatusText = (status: string) => MODEL_STATUS_TEXT[status as ModelStatus] ?? status;
const trainModeText = (mode: string) => TRAIN_MODE_TEXT[mode as TrainMode] ?? mode;
const reviewReasonTagType = (reason: string) => REVIEW_REASON_TAG[reason] ?? 'warning';
const reviewReasonText = (reason?: string | null) => (reason ? REVIEW_REASON_TEXT[reason] ?? reason : '-');
const trainState = computed(() => {
  if (store.trainMessage) return store.trainMessage;
  const request = lastRequest.value;
  if (!request) return '';
  return `最近请求 #${request.id} ${request.mode} ${request.status}${request.message ? `：${request.message}` : ''}`;
});

// ---------- 详情图 ----------
let detailChart: echarts.ECharts | null = null;

function ensureDetailChart(): echarts.ECharts | null {
  if (!detailChart && detailEl.value) {
    detailChart = echarts.init(detailEl.value);
    detailChart.on('click', handleDetailClick);
  }
  return detailChart;
}

function handleDetailClick(params: any) {
  const cut = selected.value;
  if (!cut || params.componentType !== 'series') return;
  // 折线点按类目索引，散点的第一维是支架索引
  const index = (params.seriesType === 'scatter' ? params.value[0] : params.dataIndex) + 1;
  toggleExclude(index);
}

function toggleExclude(index: number) {
  const next = new Set(exclude.value);
  if (next.has(index)) next.delete(index);
  else next.add(index);
  exclude.value = [...next];
  syncExcludeText();
  drawDetail();
}

function drawDetail() {
  const chart = ensureDetailChart();
  const cut = selected.value;
  if (!chart) return;
  if (!cut) {
    chart.clear();
    return;
  }
  const bad = new Set(cut.bad_supports ?? []);
  chart.setOption(
    {
      backgroundColor: 'transparent',
      grid: { left: 36, right: 8, top: 22, bottom: 22 },
      legend: { top: 0, textStyle: { color: '#90caf9', fontSize: 9 }, itemWidth: 12, itemHeight: 6 },
      tooltip: { trigger: 'axis' },
      xAxis: { type: 'category', data: cut.values.map((_, i) => i + 1), axisLabel: { color: '#90caf9', fontSize: 8, interval: 19 } },
      yAxis: {
        type: 'value',
        min: -2,
        max: 60,
        axisLabel: { color: '#90caf9', fontSize: 8 },
        splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
      },
      series: [
        {
          name: `第 ${cut.cut_no} 刀`,
          type: 'line',
          data: cut.values,
          symbolSize: 4,
          lineStyle: { width: 1.2, color: '#4fc3f7' },
          itemStyle: { color: '#4fc3f7' }
        },
        { name: '上一刀', type: 'line', data: cut.prev_values || [], symbol: 'none', lineStyle: { width: 1, type: 'dashed', color: '#78909c' } },
        { name: '预测', type: 'line', data: cut.predicted_values || [], symbol: 'none', lineStyle: { width: 1, type: 'dashed', color: '#e1bee7' } },
        {
          name: '读数异常',
          type: 'scatter',
          symbolSize: 7,
          itemStyle: { color: '#ff1744' },
          data: cut.values.map((value, i) => (bad.has(i + 1) ? [i, value ?? -1] : null)).filter(Boolean)
        },
        {
          name: '已忽略',
          type: 'scatter',
          symbol: 'diamond',
          symbolSize: 9,
          itemStyle: { color: '#ffeb3b' },
          data: exclude.value.map((support) => [support - 1, cut.values[support - 1] ?? -1])
        }
      ]
    },
    true
  );
}

// ---------- 数据加载 ----------
function notifyError(error: unknown) {
  ElMessage.error((error as Error).message || '操作失败');
}

async function act(fn: () => Promise<unknown>, okText: string) {
  try {
    await fn();
    ElMessage.success(okText);
  } catch (error) {
    notifyError(error);
  }
}

async function loadList(clearSelection = false) {
  try {
    const result = await fetchReviewCuts(filter.value);
    store.applyPending(result.pending_count);
    // 先保存当前勾选，刷新 rows 后再按 cut_no 恢复；新数据到达时不能把用户选择刷掉
    const keep = clearSelection ? new Set<number>() : new Set(selectedCutNos.value);
    rows.value = result.items;
    await nextTick();
    const table = tableRef.value;
    if (!table) {
      selection.value = [];
      selectedCutNos.value = new Set();
      return;
    }
    table.clearSelection();
    const restored = rows.value.filter((row) => keep.has(row.cut_no));
    restored.forEach((row) => table.toggleRowSelection(row, true));
    selection.value = restored;
    selectedCutNos.value = new Set(restored.map((row) => row.cut_no));
  } catch (error) {
    notifyError(error);
  }
}

async function loadDetail(cutNo: number) {
  try {
    const detail = await fetchReviewDetail(cutNo);
    selected.value = detail;
    exclude.value = [...(detail.excluded ?? [])];
    // 只有数据异常类原因才预填到作废说明；定期抽检/模型误差类由人自己写
    const autoReason =
      detail.status === 'pending' && isDataReason(detail.review_reason) ? reviewReasonText(detail.review_reason) : '';
    reason.value = autoReason === '-' ? '' : autoReason;
    const issues = (detail.qc?.issues ?? []).map((issue) => issue.msg).join('；');
    const reviewReason = detail.review_reason ? ` · ${reviewReasonText(detail.review_reason)}` : '';
    const humanReason = detail.reason ? ` · 说明：${detail.reason}` : '';
    detailInfo.value =
      `第 ${detail.cut_no} 刀 · ${fmt(detail.distance_m, 3)} m · ${detail.cut_time || ''} · ` +
      `${CUT_STATUS_TEXT[detail.status] || detail.status}${reviewReason}${humanReason} · ${issues || '数据正常'}`;
    syncExcludeText();
    await nextTick();
    detailChart?.resize();
    drawDetail();
  } catch (error) {
    notifyError(error);
  }
}

async function loadModels() {
  try {
    const [list, requests] = await Promise.all([fetchModels(), fetchTrainRequests()]);
    models.value = list.items;
    lastRequest.value = requests[0] ?? null;
  } catch (error) {
    notifyError(error);
  }
}

function refresh() {
  if (tab.value === 'alerts') return;
  if (tab.value === 'review') void loadList();
  else void loadModels();
}

// ---------- 忽略支架 ----------
function syncExcludeText() {
  excludeText.value = [...exclude.value].sort((a, b) => a - b).join(',');
}

function applyExcludeInput() {
  exclude.value = parseSupportList(excludeText.value, store.nSupports);
  syncExcludeText();
  drawDetail();
}

function excludeBadSupports() {
  if (!selected.value) return;
  exclude.value = [...new Set([...exclude.value, ...(selected.value.bad_supports ?? [])])];
  syncExcludeText();
  drawDetail();
}

/** 表格里只展示前 8 个支架号，避免异常支架很多时撑破单元格；完整列表在 title 中 */
function supportSummary(values: number[]): string {
  const sorted = [...new Set(values)].sort((a, b) => a - b);
  const head = sorted.slice(0, 8).map((n) => `#${n}`).join(' ');
  return sorted.length > 8 ? `${head} 等 ${sorted.length} 个` : head;
}

function issueSummary(row: any): string {
  const cut = row as CutSummary;
  const details = cut.issues_detail ?? (cut.issues ?? []).map((rule) => ({ rule, count: 0, supports: [] }));
  if (!details.length) return '数据正常';
  return details
    .map((item) => {
      const label = ISSUE_TEXT[item.rule] ?? item.rule;
      if (!item.count) return label;
      return item.rule === 'jump' || item.rule === 'stuck'
        ? `${item.count} 个支架${label}`
        : `${label}（${item.count} 个）`;
    })
    .join('；');
}

function ignoredText(row: any): string {
  const cut = row as CutSummary;
  return cut.excluded?.length ? supportSummary(cut.excluded) : '—';
}

function ignoredTitle(row: any): string {
  const cut = row as CutSummary;
  if (!cut.excluded?.length) return '';
  return `已忽略支架：${[...new Set(cut.excluded)].sort((a, b) => a - b).map((n) => `#${n}`).join('、')}`;
}

// ---------- 审核动作 ----------
function handleRowClick(row: any) {
  void loadDetail((row as CutSummary).cut_no);
}

function handleSelectionChange(rows: CutSummary[]) {
  selection.value = rows;
  selectedCutNos.value = new Set(rows.map((row) => row.cut_no));
}

function handleFilterChange() {
  clearDetail();
  void loadList(true);
}

function clearDetail() {
  selected.value = null;
  exclude.value = [];
  excludeText.value = '';
  reason.value = '';
  detailInfo.value = '';
  drawDetail();
}

function showApproved() {
  filter.value = 'approved';
  handleFilterChange();
}

async function handleReview(action: 'approve' | 'reject') {
  const cut = selected.value;
  if (!cut) return;
  let text = reason.value.trim();
  // 作废时只有数据异常类原因才自动填入；抽检/模型类原因让人自己写
  if (action === 'reject' && !text) {
    if (isDataReason(cut.review_reason)) {
      text = reviewReasonText(cut.review_reason);
      reason.value = text;
    } else {
      ElMessage.warning('请先填写作废说明');
      return;
    }
  }
  // 确认即把审核后的数据导入训练集，先弹警告框让审核人员确认
  if (action === 'approve') {
    try {
      await ElMessageBox.confirm(
        `确认将第 ${cut.cut_no} 刀纳入训练集？`,
        '确认数据',
        { type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消' }
      );
    } catch {
      return;
    }
  }
  // 先记下本刀处理后的状态，避免保存后行内“确认”按钮仍可点
  const cutNo = cut.cut_no;
  await act(async () => {
    if (action === 'approve') {
      // 与自动忽略结果一致时不传列表（null），服务端保留自动忽略；否则整体替换
      const auto = [...(cut.excluded ?? [])].sort((a, b) => a - b);
      const same = auto.length === exclude.value.length && auto.every((v, i) => v === exclude.value[i]);
      await approveCut(cutNo, same ? null : exclude.value, text || undefined);
    } else {
      await rejectCut(cutNo, text);
    }
    await loadList();
    await loadDetail(cutNo);
  }, `第 ${cutNo} 刀已${action === 'approve' ? '确认' : '作废'}`);
}

async function handleBatchApprove() {
  if (!store.pendingCount) return;
  try {
    await ElMessageBox.confirm(
      `确认将全部 ${store.pendingCount} 刀待处理数据纳入训练集？`,
      '批量确认',
      {
        type: 'warning',
        confirmButtonText: '确认',
        cancelButtonText: '取消'
      }
    );
  } catch {
    return;
  }
  await act(async () => {
    await batchApprove(true);
    await loadList(true);
    clearDetail();
  }, '已全部确认');
}

async function handleBatchRejectAll() {
  if (!store.pendingCount) return;
  try {
    await ElMessageBox.confirm(
      `确认作废全部 ${store.pendingCount} 刀待处理数据？说明统一记为“批量作废”。`,
      '批量作废',
      { type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消' }
    );
  } catch {
    return;
  }
  await act(async () => {
    await batchReject(true, [], '批量作废');
    await loadList(true);
    clearDetail();
  }, '已全部作废');
}

/** 对表格勾选的行执行批量确认/作废；作废说明优先复用选中行统一的数据异常原因 */
async function handleBatchSelected(action: 'approve' | 'reject') {
  const cuts = selection.value;
  if (!cuts.length) return;
  const cutNos = cuts.map((cut) => cut.cut_no);
  const label = action === 'approve' ? '确认' : '作废';
  let rejectReason = '批量作废';
  if (action === 'reject') {
    const reasons = new Set(
      cuts.map((cut) => cut.review_reason).filter((value): value is string => Boolean(value) && isDataReason(value))
    );
    if (reasons.size === 1) rejectReason = reviewReasonText([...reasons][0]);
  }
  try {
    await ElMessageBox.confirm(
      action === 'reject'
        ? `确认作废选中的 ${cutNos.length} 刀？说明统一记为“${rejectReason}”。`
        : `确认将选中的 ${cutNos.length} 刀纳入训练集？`,
      `批量${label}`,
      { type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消' }
    );
  } catch {
    return;
  }
  await act(async () => {
    if (action === 'approve') await batchApprove(false, cutNos);
    else await batchReject(false, cutNos, rejectReason);
    await loadList(true);
    clearDetail();
  }, `已批量${label} ${cutNos.length} 刀`);
}

// ---------- 设置 / 模型 ----------
function fillSettings() {
  const s = store.settings;
  form.review_mode = s.review_mode;
  form.auto_promote = s.auto_promote;
  form.train_every_n_cuts = s.train_every_n_cuts;
  form.warn_mpa = s.warn_mpa;
  form.danger_mpa = s.danger_mpa;
}

async function handleReviewModeChange(value: ReviewMode) {
  await act(async () => {
    await store.saveSettings({ review_mode: value });
  }, '审核模式已保存');
}

async function handleAutoPromoteChange(value: boolean | string | number) {
  await act(async () => {
    await store.saveSettings({ auto_promote: Boolean(value) });
  }, '设置已保存');
}

async function handleSaveSettings() {
  await act(
    () =>
      store.saveSettings({
        train_every_n_cuts: form.train_every_n_cuts,
        warn_mpa: form.warn_mpa,
        danger_mpa: form.danger_mpa
      }),
    '设置已保存'
  );
}

async function handleTrain(mode: TrainMode) {
  await act(async () => {
    await requestTrain(mode);
    await loadModels();
  }, '训练请求已提交（需运行训练器 pixi run trainer）');
}

async function handleActivate(version: string) {
  try {
    await ElMessageBox.confirm(`确认上线 ${version}？当前在线版本将转为历史版本，可随时切回。`, '模型上线', {
      type: 'warning',
      confirmButtonText: '确认上线',
      cancelButtonText: '取消'
    });
  } catch {
    return;
  }
  await act(async () => {
    await activateModel(version);
    await loadModels();
  }, `${version} 已上线`);
}

// ---------- 抽屉开关 / 空闲退出 ----------
let idleTimer: number | undefined;

function resetIdle() {
  window.clearTimeout(idleTimer);
  idleTimer = window.setTimeout(() => close(), DRAWER_IDLE_MS);
}

function open() {
  visible.value = true;
  // 不依赖 el-drawer 的 @opened 动画事件：直接在这里拉取列表，避免首次打开为空
  fillSettings();
  refresh();
  resetIdle();
}

function close() {
  visible.value = false;
}

function toggle() {
  if (visible.value) close();
  else open();
}

async function handleOpened() {
  resetIdle();
  await nextTick();
  if (detailChart) detailChart.resize();
  else if (selected.value) drawDetail();
}

function handleClosed() {
  window.clearTimeout(idleTimer);
  selected.value = null;
  exclude.value = [];
  excludeText.value = '';
  reason.value = '';
  detailInfo.value = '';
}

function handleTabChange() {
  refresh();
  nextTick(() => detailChart?.resize());
}

watch(
  () => store.settings,
  () => fillSettings(),
  { deep: true }
);

// 推送触发的刷新：仅当抽屉打开且停留在对应页签时执行
watch(
  () => store.reviewTick,
  () => {
    if (visible.value && tab.value === 'review') void loadList();
  }
);

watch(
  () => store.modelTick,
  () => {
    if (visible.value && tab.value === 'models') void loadModels();
  }
);

useEventListener(window, 'resize', () => detailChart?.resize());

onUnmounted(() => {
  window.clearTimeout(idleTimer);
  detailChart?.dispose();
  detailChart = null;
});

defineExpose({ open, close, toggle });
</script>

<style scoped>
.drawer-inner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  min-height: 0;
}

.drawer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.drawer-tabs {
  flex: 0 0 auto;
  margin-right: auto;
}

.drawer-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  overflow: hidden;
}

.drawer-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #90caf9;
  flex-shrink: 0;
}

.drawer-list {
  min-height: 80px;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
  flex-shrink: 0;
}

.detail-chart {
  height: 210px;
  flex-shrink: 0;
}

.qc-hint {
  font-size: 10px;
  color: #5f7f9e;
}

.alert-empty {
  padding: 16px 0;
  text-align: center;
  font-size: 11px;
  color: #90caf9;
}

.drawer-alerts {
  flex: 1;
  min-height: 0;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}

.train-state {
  font-size: 11px;
  color: #90caf9;
  word-break: break-all;
}

.support-hint {
  margin-top: 1px;
  font-size: 10px;
  line-height: 1.3;
  color: #ffb74d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
