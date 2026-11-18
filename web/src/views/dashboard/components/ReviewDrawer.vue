<template>
  <el-drawer
    v-model="visible"
    class="screen-drawer"
    size="700px"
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
        <span class="mode-chip">{{ REVIEW_MODE_TEXT[store.settings.review_mode] }}</span>
        <el-button size="small" aria-label="关闭" @click="close">✕</el-button>
      </div>

      <!-- ===== 数据审核 ===== -->
      <div v-show="tab === 'review'" class="drawer-body">
        <div class="drawer-row toolbar">
          <el-select v-model="filter" style="width: 108px" size="small" @change="handleFilterChange">
            <el-option label="待处理" value="pending" />
            <el-option label="已作废" value="rejected" />
            <el-option label="已确认/放行" value="approved" />
          </el-select>
          <span class="qc-hint">
            {{ filter === 'pending' ? `待处理 ${store.pendingCount} 刀` : `已选 ${selection.length} 条` }}
          </span>
          <el-button
            v-if="filter === 'pending' && !store.pendingCount"
            link
            type="primary"
            @click="showApproved"
          >
            查看已确认/放行数据
          </el-button>
          <div class="toolbar-actions">
            <template v-if="selection.length > 1">
              <el-button type="success" plain size="small" @click="handleBatchSelected('approve')">批量确认</el-button>
              <el-button type="danger" plain size="small" @click="handleBatchSelected('reject')">批量作废</el-button>
            </template>
            <template v-else-if="filter === 'pending'">
              <el-button type="success" plain size="small" :disabled="!store.pendingCount" @click="handleBatchApprove">
                全部确认
              </el-button>
              <el-button type="danger" plain size="small" :disabled="!store.pendingCount" @click="handleBatchRejectAll">
                全部作废
              </el-button>
            </template>
          </div>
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
            <el-table-column prop="cut_no" label="刀号" width="52" />
            <el-table-column label="推进(m)" width="66">
              <template #default="{ row }">{{ fmt(row.distance_m, 1) }}</template>
            </el-table-column>
            <el-table-column prop="cut_time" label="进刀时间" width="126" />
            <el-table-column label="状态" width="72">
              <template #default="{ row }">
                <el-tag :type="reviewTagType(row.status)" size="small">{{ cutStatusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="原因 / 数据情况" min-width="170">
              <template #default="{ row }">
                <div class="reason-cell">
                  <el-tag
                    v-if="row.status === 'pending' && row.review_reason"
                    :type="reviewReasonTagType(row.review_reason)"
                    size="small"
                  >
                    {{ reviewReasonText(row.review_reason) }}
                  </el-tag>
                  <span class="issue-text">{{ issueSummary(row) }}</span>
                  <span v-if="row.excluded?.length" class="excluded-chip" :title="ignoredTitle(row)">
                    忽略 {{ row.excluded.length }} 个
                  </span>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-show="singleMode" class="detail-block">
          <div class="detail-head">
            <div class="detail-info">{{ detailInfo }}</div>
            <div class="detail-actions">
              <el-button type="success" size="small" :disabled="!canReview" @click="handleReview('approve')">确认</el-button>
              <el-button type="danger" size="small" :disabled="!canReview" @click="handleReview('reject')">作废</el-button>
            </div>
          </div>
          <div ref="detailEl" class="detail-chart"></div>

          <div class="drawer-row">
            <el-button link type="primary" @click="toggleAdvanced">
              {{ advanced ? '▾' : '▸' }} 更多：手动调整忽略支架
            </el-button>
          </div>
          <div v-show="advanced" class="drawer-row">
            <span>忽略支架</span>
            <el-input v-model="excludeText" placeholder="如 12,35,100" aria-label="忽略支架号" style="width: 180px" @change="applyExcludeInput" />
            <el-button type="warning" plain @click="excludeBadSupports">忽略异常支架</el-button>
            <span class="qc-hint">{{ excludedHint }}</span>
          </div>
          <div v-show="advanced" class="drawer-row qc-hint">提示：点击曲线上的点可忽略/恢复该支架</div>
        </div>
        <div v-show="!singleMode" class="drawer-row qc-hint">
          {{ batchMode ? `已选 ${selection.length} 条，可批量确认/作废` : '点击一行查看详情；勾选多行可批量处理' }}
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
import echarts from '@/utils/echarts';
import type { EChartsType } from 'echarts/core';
import {
  approveCut,
  batchApprove,
  batchReject,
  fetchReviewCuts,
  fetchReviewDetail,
  rejectCut
} from '@/api';
import type { CutDetail, CutSummary, ReviewStatus } from '@/api/types';
import { DRAWER_IDLE_MS } from '@/config';
import { CUT_STATUS_TEXT, ISSUE_TEXT, LEVEL_CLASS, REVIEW_MODE_TEXT, REVIEW_REASON_TAG, REVIEW_REASON_TEXT, REVIEW_TAG } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, parseSupportList } from '@/utils/format';

/**
 * 数据审核抽屉。
 *
 * 术语以 docs/界面术语表.md 为准：数据检查、待处理、已确认、自动放行、已作废、忽略支架。
 * - 关闭抽屉（含 60s 无操作）自动收起；
 * - 审核模式下可忽略/恢复支架，点击曲线上的点可切换忽略状态；
 * - 模型管理已拆到顶栏“设置”打开，本抽屉只保留数据审核与预警信息。
 */
const store = useScreenStore();

const TAB_OPTIONS = [
  { label: '数据审核', value: 'review' },
  { label: '预警信息', value: 'alerts' }
];

const visible = ref(false);
const tab = ref('review');
const filter = ref('pending');
const rows = ref<CutSummary[]>([]);
const selection = ref<CutSummary[]>([]);
/** 与 Element Plus 表格的选择状态分开保存：列表刷新时用它恢复勾选 */
const selectedCutNos = ref<Set<number>>(new Set());
/** 程序化恢复勾选时置位，避免把刷新当成用户选择去重载详情 */
let suppressSelection = false;
const tableRef = ref<{ clearSelection: () => void; toggleRowSelection: (row: CutSummary, selected?: boolean) => void }>();
const selected = ref<CutDetail | null>(null);
/** 手动调整忽略支架的折叠区；换刀、关闭抽屉都回到折叠态 */
const advanced = ref(false);
const exclude = ref<number[]>([]);
const excludeText = ref('');
/** 仅作提交值：作废说明由待处理原因生成，不再由界面输入 */
const reason = ref('');
const detailInfo = ref('');
const detailEl = ref<HTMLDivElement>();
const alerts = computed(() => store.alerts.slice(0, 50));

const canReview = computed(() => selected.value !== null);
/** 单选一行进入单刀模式（曲线、高级、确认/作废）；多选进入批处理模式 */
const singleMode = computed(() => selection.value.length === 1);
const batchMode = computed(() => selection.value.length > 1);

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
const cutStatusText = (status: string) => CUT_STATUS_TEXT[status as ReviewStatus] ?? status;
const reviewReasonTagType = (reason: string) => REVIEW_REASON_TAG[reason] ?? 'warning';
const reviewReasonText = (reason?: string | null) => (reason ? REVIEW_REASON_TEXT[reason] ?? reason : '-');

// ---------- 详情图 ----------
let detailChart: EChartsType | null = null;

function ensureDetailChart(): EChartsType | null {
  if (!detailChart && detailEl.value) {
    detailChart = echarts.init(detailEl.value);
    detailChart.on('click', handleDetailClick);
  }
  return detailChart;
}

function handleDetailClick(params: any) {
  const cut = selected.value;
  if (!advanced.value || !cut || params.componentType !== 'series') return;
  // 折线点按类目索引，散点的第一维是支架索引
  const index = (params.seriesType === 'scatter' ? params.value[0] : params.dataIndex) + 1;
  toggleExclude(index);
}

/** 折叠等于放弃未提交改动：收起时把 exclude 恢复为质检结果 */
function toggleAdvanced() {
  advanced.value = !advanced.value;
  if (!advanced.value) {
    exclude.value = [...(selected.value?.excluded ?? [])];
    syncExcludeText();
    drawDetail();
  }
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
      xAxis: {
        type: 'category',
        data: cut.values.map((_, i) => i + 1),
        axisLabel: { color: '#90caf9', fontSize: 8, interval: 19 },
        axisLine: { lineStyle: { color: '#3a6ea5' } }
      },
      yAxis: {
        type: 'value',
        min: -2,
        max: 60,
        axisLabel: { color: '#90caf9', fontSize: 8 },
        axisLine: { show: true, lineStyle: { color: '#3a6ea5', width: 1 } },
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
          data: (advanced.value ? exclude.value : cut.excluded ?? []).map((support) => [support - 1, cut.values[support - 1] ?? -1])
        }
      ]
    },
    true
  );
}

/** 详情区折叠时容器没有尺寸，避免 echarts 报 “Dom has no width or height” */
function resizeDetail() {
  if (detailChart && singleMode.value) detailChart.resize();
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
    // 恢复勾选不是用户操作：不要触发详情重载，否则推送刷新会冲掉正在编辑的忽略支架
    suppressSelection = true;
    table.clearSelection();
    const restored = rows.value.filter((row) => keep.has(row.cut_no));
    restored.forEach((row) => table.toggleRowSelection(row, true));
    suppressSelection = false;
    selection.value = restored;
    selectedCutNos.value = new Set(restored.map((row) => row.cut_no));
    // 当前详情对应的刀已不在列表中（被别处处理），退出单刀模式
    if (!restored.length && selected.value) clearDetail();
  } catch (error) {
    notifyError(error);
  }
}

async function loadDetail(cutNo: number) {
  advanced.value = false;
  try {
    const detail = await fetchReviewDetail(cutNo);
    selected.value = detail;
    exclude.value = [...(detail.excluded ?? [])];
    reason.value = '';
    const issues = (detail.qc?.issues ?? []).map((issue) => issue.msg).join('；');
    const reviewReason = detail.review_reason ? ` · ${reviewReasonText(detail.review_reason)}` : '';
    const humanReason = detail.reason ? ` · 说明：${detail.reason}` : '';
    detailInfo.value =
      `第 ${detail.cut_no} 刀 · ${fmt(detail.distance_m, 3)} m · ${detail.cut_time || ''} · ` +
      `${CUT_STATUS_TEXT[detail.status] || detail.status}${reviewReason}${humanReason} · ${issues || '数据正常'}`;
    syncExcludeText();
    await nextTick();
    resizeDetail();
    drawDetail();
  } catch (error) {
    notifyError(error);
  }
}

function refresh() {
  if (tab.value === 'alerts') return;
  if (tab.value === 'review') void loadList();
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

function ignoredTitle(row: any): string {
  const cut = row as CutSummary;
  if (!cut.excluded?.length) return '';
  return `已忽略支架：${[...new Set(cut.excluded)].sort((a, b) => a - b).map((n) => `#${n}`).join('、')}`;
}

// ---------- 审核动作 ----------
/** 点击行 = 独占单选该行：取消其他勾选，勾上本行，进入单刀模式 */
function handleRowClick(row: any, column?: { type?: string } | null) {
  // 点勾选框交给 selection-change 处理，否则无法多选
  if (column?.type === 'selection') return;
  const cut = row as CutSummary;
  if (selectedCutNos.value.size === 1 && selectedCutNos.value.has(cut.cut_no)) return;
  suppressSelection = true;
  tableRef.value?.clearSelection();
  tableRef.value?.toggleRowSelection(cut, true);
  suppressSelection = false;
  selection.value = [cut];
  selectedCutNos.value = new Set([cut.cut_no]);
  void loadDetail(cut.cut_no);
}

/** 勾选变化：单选一行自动选中并显示详情，多选进入批处理模式，0 行退出详情 */
function handleSelectionChange(rows: CutSummary[]) {
  if (suppressSelection) return;
  selection.value = rows;
  selectedCutNos.value = new Set(rows.map((row) => row.cut_no));
  if (rows.length === 1) {
    if (selected.value?.cut_no !== rows[0].cut_no) void loadDetail(rows[0].cut_no);
  } else {
    clearDetail();
  }
}

function handleFilterChange() {
  clearDetail();
  void loadList(true);
}

function clearDetail() {
  selected.value = null;
  advanced.value = false;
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

/** 与质检自动忽略结果一致时不必提交列表：服务端保留自动忽略 */
function sameExcluded(auto: number[] | undefined, list: number[]): boolean {
  const base = [...(auto ?? [])].sort((a, b) => a - b);
  const next = [...list].sort((a, b) => a - b);
  return base.length === next.length && base.every((v, i) => v === next[i]);
}

/** 作废说明按待处理原因生成，数据异常类沿用原因文案，其余记为「人工作废」 */
function rejectReasonFor(cut: CutDetail): string {
  return isDataReason(cut.review_reason) ? reviewReasonText(cut.review_reason) : '人工作废';
}

async function handleReview(action: 'approve' | 'reject') {
  const cut = selected.value;
  if (!cut) return;
  // 先记下本刀处理后的状态，避免保存后行内“确认”按钮仍可点
  const cutNo = cut.cut_no;
  await act(async () => {
    if (action === 'approve') {
      // 折叠态或未改动时传 null，服务端保留自动忽略；展开且改动后整体替换
      const submitExclude = advanced.value && !sameExcluded(cut.excluded, exclude.value) ? exclude.value : null;
      await approveCut(cutNo, submitExclude, undefined);
    } else {
      reason.value = rejectReasonFor(cut);
      await rejectCut(cutNo, reason.value);
    }
    await loadList();
    // 处理后的刀若已不在当前列表，退出单刀模式；仍在列表则刷新它的状态
    if (selectedCutNos.value.has(cutNo)) await loadDetail(cutNo);
    else clearDetail();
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
      `确认作废全部 ${store.pendingCount} 刀待处理数据？作废后不再进入训练集，说明统一记为“批量作废”。此操作不影响已确认数据。`,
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

// ---------- 抽屉开关 / 空闲退出 ----------
let idleTimer: number | undefined;

function resetIdle() {
  window.clearTimeout(idleTimer);
  idleTimer = window.setTimeout(() => close(), DRAWER_IDLE_MS);
}

function open() {
  visible.value = true;
  // 不依赖 el-drawer 的 @opened 动画事件：直接在这里拉取列表，避免首次打开为空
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
  if (detailChart) resizeDetail();
  else if (selected.value) drawDetail();
}

function handleClosed() {
  window.clearTimeout(idleTimer);
  // 关闭即退出选择：重新打开回到「未选中」状态，详情区不残留空壳
  tableRef.value?.clearSelection();
  selection.value = [];
  selectedCutNos.value = new Set();
  selected.value = null;
  advanced.value = false;
  exclude.value = [];
  excludeText.value = '';
  reason.value = '';
  detailInfo.value = '';
}

function handleTabChange() {
  refresh();
  nextTick(resizeDetail);
}

// 推送触发的刷新：仅当抽屉打开且停留在对应页签时执行
watch(
  () => store.reviewTick,
  () => {
    if (visible.value && tab.value === 'review') void loadList();
  }
);

// 切换工作面（T12，必须修）：清空旧面的列表/勾选/详情并重新拉取。
// 绝不能按刀号自动重新选中——两个面的刀号有重叠，会把审核提交到另一个面的同号刀上。
watch(
  () => store.faceId,
  () => {
    selectedCutNos.value = new Set();
    selection.value = [];
    clearDetail();
    rows.value = [];
    tableRef.value?.clearSelection();
    if (visible.value && tab.value === 'review') void loadList(true);
  }
);

useEventListener(window, 'resize', resizeDetail);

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

.mode-chip {
  padding: 1px 8px;
  border: 1px solid #1e3a5a;
  border-radius: 10px;
  color: #90caf9;
  font-size: 10px;
  flex-shrink: 0;
}

.toolbar {
  justify-content: flex-start;
}

.toolbar-actions {
  display: inline-flex;
  gap: 6px;
  margin-left: auto;
}

.reason-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.issue-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.excluded-chip {
  flex-shrink: 0;
  padding: 0 5px;
  border: 1px solid rgba(255, 235, 59, 0.35);
  border-radius: 8px;
  color: #ffeb3b;
  font-size: 10px;
}

.detail-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.detail-info {
  flex: 1;
  min-width: 0;
  color: #90caf9;
  font-size: 12px;
  line-height: 1.4;
}

.detail-actions {
  display: inline-flex;
  gap: 6px;
  flex-shrink: 0;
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

.detail-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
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
