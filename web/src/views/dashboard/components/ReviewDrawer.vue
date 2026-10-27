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
          <el-select v-model="form.review_mode" style="width: 176px" @change="handleReviewModeChange">
            <el-option v-for="(label, value) in REVIEW_MODE_TEXT" :key="value" :label="label" :value="value" />
          </el-select>
          <span>列表</span>
          <el-select v-model="filter" style="width: 88px" @change="handleFilterChange">
            <el-option label="待审" value="pending" />
            <el-option label="已驳回" value="rejected" />
            <el-option label="已通过" value="approved" />
          </el-select>
          <el-button type="success" plain :disabled="!store.pendingCount" @click="handleBatchApprove">全部待审通过</el-button>
          <el-button
            v-if="filter === 'pending' && !store.pendingCount"
            link
            type="primary"
            @click="showApproved"
          >
            查看已通过数据
          </el-button>
        </div>

        <div class="drawer-list">
          <el-table
            :data="rows"
            height="220"
            size="small"
            highlight-current-row
            row-key="cut_no"
            :current-row-key="selected?.cut_no"
            :empty-text="emptyText"
            @row-click="handleRowClick"
          >
            <el-table-column prop="cut_no" label="刀号" width="56" />
            <el-table-column label="推进(m)" width="72">
              <template #default="{ row }">{{ fmt(row.distance_m, 1) }}</template>
            </el-table-column>
            <el-table-column prop="cut_time" label="进刀时间" width="138" />
            <el-table-column label="状态" width="78">
              <template #default="{ row }">
                <el-tag :type="reviewTagType(row.status)" size="small">{{ STATUS_TEXT[row.status] || row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="待审原因" width="84">
              <template #default="{ row }">
                <el-tag
                  v-if="row.status === 'pending' && row.review_reason"
                  :type="reviewReasonTagType(row.review_reason)"
                  size="small"
                >
                  {{ reviewReasonText(row.review_reason) }}
                </el-tag>
                <span v-else>-</span>
              </template>
            </el-table-column>
            <el-table-column label="质检问题" width="104">
              <template #default="{ row }">{{ row.issues.join(',') || '-' }}</template>
            </el-table-column>
            <el-table-column label="备注">
              <template #default="{ row }">{{ remarkText(row) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <div class="drawer-row">{{ detailInfo || '选择一刀查看详情；点击曲线上的点可剔除/恢复该支架' }}</div>
        <div ref="detailEl" class="detail-chart"></div>

        <div class="drawer-row">
          <span>剔除支架</span>
          <el-input v-model="excludeText" placeholder="如 12,35,100" aria-label="剔除支架号" style="width: 180px" @change="applyExcludeInput" />
          <el-button type="warning" plain :disabled="!selected" @click="excludeBadSupports">剔除质检异常</el-button>
          <span class="qc-hint">质检自动剔除的支架已预填，清空后点“通过”即保留自动剔除结果</span>
        </div>
        <div class="drawer-row">
          <span>原因</span>
          <el-input v-model="reason" placeholder="驳回时必填" aria-label="审核原因" style="width: 200px" />
          <el-button type="success" :disabled="!canReview" @click="handleReview('approve')">通过</el-button>
          <el-button type="danger" :disabled="!canReview" @click="handleReview('reject')">驳回</el-button>
        </div>
      </div>

      <!-- ===== 模型管理 ===== -->
      <div v-show="tab === 'models'" class="drawer-body">
        <div class="drawer-row">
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
                <el-tag :type="modelTagType(row.status)" size="small">{{ STATUS_TEXT[row.status] || row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="方式" width="54">
              <template #default="{ row }">{{ STATUS_TEXT[row.mode] || row.mode }}</template>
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
  fetchModels,
  fetchReviewCuts,
  fetchReviewDetail,
  fetchTrainRequests,
  rejectCut,
  requestTrain
} from '@/api';
import type { CutDetail, CutSummary, ModelStatus, ModelVersion, ReviewMode, ReviewStatus, Settings, TrainMode, TrainRequest } from '@/api/types';
import { DRAWER_IDLE_MS } from '@/config';
import { MODEL_TAG, REVIEW_MODE_TEXT, REVIEW_REASON_TAG, REVIEW_REASON_TEXT, REVIEW_TAG, STATUS_TEXT } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, parseSupportList } from '@/utils/format';

/**
 * 审核 / 模型管理抽屉。
 *
 * 与原大屏行为保持一致：
 * - 关闭抽屉（含 60s 无操作）自动收起；
 * - 审核模式下可勾选/剔除支架，点击曲线上的点可切换剔除状态；
 * - 模型可查看指标并上线候选/历史版本。
 */
const store = useScreenStore();

const TAB_OPTIONS = [
  { label: '数据审核', value: 'review' },
  { label: '模型管理', value: 'models' }
];

const visible = ref(false);
const tab = ref('review');
const filter = ref('pending');
const rows = ref<CutSummary[]>([]);
const selected = ref<CutDetail | null>(null);
const exclude = ref<number[]>([]);
const excludeText = ref('');
const reason = ref('');
const detailInfo = ref('');
const models = ref<ModelVersion[]>([]);
const lastRequest = ref<TrainRequest | null>(null);
const detailEl = ref<HTMLDivElement>();
const form = reactive<Settings>({ ...store.settings });

const canReview = computed(() => selected.value !== null);

const emptyText = computed(() => {
  if (filter.value === 'pending') {
    return store.pendingCount ? '暂无记录' : '暂无待审数据：hybrid 模式下质检正常的刀会自动通过';
  }
  if (filter.value === 'rejected') return '暂无驳回记录';
  return '暂无已通过记录';
});

/** 表格里的状态是字符串，统一在这里收窄成标签配色 */
const reviewTagType = (status: string) => REVIEW_TAG[status as ReviewStatus] ?? 'info';
const modelTagType = (status: string) => MODEL_TAG[status as ModelStatus] ?? 'info';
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
          name: '质检异常',
          type: 'scatter',
          symbolSize: 7,
          itemStyle: { color: '#ff1744' },
          data: cut.values.map((value, i) => (bad.has(i + 1) ? [i, value ?? -1] : null)).filter(Boolean)
        },
        {
          name: '剔除',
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

async function loadList() {
  try {
    const result = await fetchReviewCuts(filter.value);
    store.applyPending(result.pending_count);
    rows.value = result.items;
  } catch (error) {
    notifyError(error);
  }
}

async function loadDetail(cutNo: number) {
  try {
    const detail = await fetchReviewDetail(cutNo);
    selected.value = detail;
    exclude.value = [...(detail.excluded ?? [])];
    reason.value = '';
    const issues = (detail.qc?.issues ?? []).map((issue) => issue.msg).join('；');
    const reviewReason = detail.review_reason ? ` · ${reviewReasonText(detail.review_reason)}` : '';
    detailInfo.value =
      `第 ${detail.cut_no} 刀 · ${fmt(detail.distance_m, 3)} m · ${detail.cut_time || ''} · ` +
      `${STATUS_TEXT[detail.status] || detail.status}${reviewReason} · ${issues || '质检正常'}`;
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
  if (tab.value === 'review') void loadList();
  else void loadModels();
}

// ---------- 剔除支架 ----------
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

function remarkText(row: any): string {
  const cut = row as CutSummary;
  return [cut.excluded?.length ? `剔除 ${cut.excluded.length}` : '', cut.reason ?? ''].filter(Boolean).join(' ');
}

// ---------- 审核动作 ----------
function handleRowClick(row: any) {
  void loadDetail((row as CutSummary).cut_no);
}

function handleFilterChange() {
  selected.value = null;
  exclude.value = [];
  excludeText.value = '';
  drawDetail();
  void loadList();
}

function showApproved() {
  filter.value = 'approved';
  handleFilterChange();
}

async function handleReview(action: 'approve' | 'reject') {
  const cut = selected.value;
  if (!cut) return;
  const text = reason.value.trim();
  if (action === 'reject' && !text) {
    ElMessage.warning('驳回需要填写原因');
    return;
  }
  // 通过即把审核后的数据导入训练集，先弹警告框让审核人员确认
  if (action === 'approve') {
    try {
      await ElMessageBox.confirm(
        `确认导入第 ${cut.cut_no} 刀审核后的数据？导入后将纳入训练。`,
        '审核确认',
        { type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消' }
      );
    } catch {
      return;
    }
  }
  // 先记下本刀过审后的状态，避免保存后行内“通过”按钮仍可点
  const cutNo = cut.cut_no;
  await act(async () => {
    if (action === 'approve') {
      // 与自动剔除结果一致时不传列表（null），服务端保留自动剔除；否则整体替换
      const auto = [...(cut.excluded ?? [])].sort((a, b) => a - b);
      const same = auto.length === exclude.value.length && auto.every((v, i) => v === exclude.value[i]);
      await approveCut(cutNo, same ? null : exclude.value, text || undefined);
    } else {
      await rejectCut(cutNo, text);
    }
    await loadList();
    await loadDetail(cutNo);
  }, `第 ${cutNo} 刀已${action === 'approve' ? '通过' : '驳回'}`);
}

async function handleBatchApprove() {
  if (!store.pendingCount) return;
  try {
    await ElMessageBox.confirm(
      `确认导入全部 ${store.pendingCount} 刀待审数据？导入后将纳入训练。`,
      '批量审核',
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
    await loadList();
  }, '已全部通过');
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
}

function close() {
  visible.value = false;
}

function toggle() {
  if (visible.value) close();
  else open();
}

async function handleOpened() {
  fillSettings();
  refresh();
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

.train-state {
  font-size: 11px;
  color: #90caf9;
  word-break: break-all;
}
</style>
