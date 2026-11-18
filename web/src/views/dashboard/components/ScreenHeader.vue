<template>
  <div class="header">
    <h1>
      <span class="system-title">液压支架立柱压力智能监测与预测系统</span>
    </h1>
    <div class="status-bar">
      <el-button size="small" class="back-btn" title="返回首页" @click="emit('back-list')">← 返回首页</el-button>
      <el-select
        v-if="selectableFaces.length > 1"
        v-model="currentFaceId"
        size="small"
        class="face-select"
        placeholder="选择工作面"
      >
        <el-option
          v-for="face in selectableFaces"
          :key="face.id"
          :label="face.name || face.id"
          :value="face.id"
        />
      </el-select>
      <span v-else class="face-name" :title="currentFaceName">{{ currentFaceName }}</span>
      <span
        v-if="recognizerWarning"
        class="recog-warn"
        :title="recognizerWarning"
      >识别精度未验证</span>
      <span
        v-if="opc?.demo?.mismatch"
        class="recog-warn"
        :title="opc.demo.mismatch"
      >mock 进度不一致</span>
      <el-popover
        placement="bottom-end"
        :width="560"
        :trigger="['hover', 'click']"
        popper-class="opc-popover"
        @show="onOpcShow"
        @hide="opcVisible = false"
      >
        <template #reference>
          <button type="button" class="srv-chip opc-btn" :class="opcClass" title="OPC UA 连接状态，悬停或点击查看详情">
            OPC {{ opcText }}
          </button>
        </template>
        <div v-if="opc" class="opc-panel">
          <div class="opc-head">
            <span class="opc-face">{{ opc.name }}</span>
            <span class="opc-state" :class="{ off: !opc.connected }">{{ opcText }}</span>
          </div>
          <div class="opc-device">{{ opcDeviceSummary }}</div>
          <div class="opc-grid">
            <span class="k">地址</span><span class="v mono">{{ opc.url || '-' }}</span>
            <span class="k">IP / 端口</span><span class="v mono">{{ opcEndpoint }}</span>
            <span class="k">数据源</span><span class="v">{{ opcSourceText }}</span>
            <span class="k">点位总数</span><span class="v">{{ opc.tag_count }} 个（{{ opc.point_count }} 点/台）</span>
            <span class="k">采集周期</span><span class="v">{{ opc.refresh_seconds }} 秒</span>
            <template v-if="opc.demo">
              <span class="k">演示节奏</span>
              <span class="v">{{ demoText }}</span>
            </template>
            <span class="k">最近采集</span><span class="v mono">{{ opc.last_read_at || '暂无' }}</span>
            <span class="k">检修</span><span class="v">{{ maintenanceText }}</span>
            <span class="k">本地时间</span><span class="v mono">{{ clockText(opc.clock.local) }}</span>
            <span class="k">OPC 时间</span><span class="v mono">{{ clockText(opc.clock.opc) }}</span>
            <span class="k">偏差</span><span class="v mono" :class="{ warn: Math.abs(opc.clock.offset_seconds || 0) >= 60 }">{{ offsetText(opc.clock.offset_seconds) }}</span>
          </div>
          <div v-if="opc.demo?.mismatch" class="opc-warning">{{ opc.demo.mismatch }}</div>
          <div v-if="opc.clock.warning" class="opc-warning">{{ opc.clock.warning }}</div>
          <div v-if="opc.clock.error" class="opc-error">时钟读取失败：{{ opc.clock.error }}</div>
          <div v-if="opc.last_error" class="opc-error">
            最近错误：{{ opc.last_error }}<small v-if="opc.last_error_at">（{{ opc.last_error_at }}）</small>
          </div>
          <div v-if="store.opcStatusError" class="opc-error">刷新失败：{{ store.opcStatusError }}</div>

          <!-- 快速查看最近数据：分钟级曲线 / 最近几刀，不必打开历史抽屉 -->
          <div class="opc-trend">
            <div class="opc-trend-head">
              <span class="opc-trend-title">最近数据</span>
              <el-radio-group v-model="trendMode" size="small">
                <el-radio-button value="minutes">分钟曲线</el-radio-button>
                <el-radio-button value="cuts">最近几刀</el-radio-button>
              </el-radio-group>
              <el-button link size="small" :loading="trendLoading" @click="loadTrend(true)">刷新</el-button>
            </div>
            <div v-if="trendError" class="opc-error">{{ trendError }}</div>
            <div ref="trendChartEl" class="opc-trend-chart"></div>
            <div class="opc-trend-meta">{{ trendSummary }}</div>
          </div>

          <div class="opc-actions">
            <el-button v-if="maintenanceAction" size="small" :loading="maintenanceBusy" @click="toggleMaintenance">
              {{ maintenanceAction }}
            </el-button>
            <el-button size="small" @click="emit('open-history')">查看历史数据</el-button>
          </div>
        </div>
        <div v-else class="opc-panel opc-empty">
          {{ store.opcStatusError || '正在读取 OPC 状态…' }}
        </div>
      </el-popover>
      <el-button
        size="small"
        class="review-btn"
        :class="{ 'has-pending': store.pendingCount > 0, backlog: store.pendingBacklog }"
        :title="reviewTitle"
        @click="emit('open-review')"
      >
        待处理 {{ store.pendingCount }}<template v-if="store.pendingBacklog"> · 积压</template>
      </el-button>
      <el-button
        size="small"
        class="history-btn"
        title="查看每一刀、每个支架的历史数据"
        @click="emit('open-history')"
      >
        历史数据
      </el-button>
      <el-dropdown
        trigger="click"
        class="settings-dropdown"
        @command="onSettingsCommand"
      >
        <el-button
          size="small"
          class="settings-btn"
          title="模型管理与刀号标定"
        >
          设置 ▾
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="model">模型管理</el-dropdown-item>
            <el-dropdown-item command="anchor">刀号标定</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <span class="time-display">{{ clock.text }}</span>
    </div>
    <CutAnchorDialog v-model="anchorVisible" :face-id="store.faceId" @saved="onAnchorSaved" />
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { useRouter } from 'vue-router';
import * as api from '@/api';
import type { OpcTrend } from '@/api/types';
import { entryAllowed } from '@/utils/faceState';
import { useScreenStore } from '@/store/modules/screen';
import { useClock } from '@/composables/useClock';
import { useECharts } from '@/composables/useECharts';
import { fmt } from '@/utils/format';
import CutAnchorDialog from './CutAnchorDialog.vue';

/**
 * 顶栏：系统标题 + 工作面名称/选择器 + OPC 状态 + 待处理 / 历史数据 / 设置下拉 + 时钟。
 * 只有一个工作面时直接显示名称，多于一个时才显示切换器。
 * “设置”是点击展开的下拉菜单（悬停展开会和 OPC 胶囊的悬停弹层打架）：
 * “模型管理”打开模型管理对话框，“刀号标定”打开刀号标定对话框。
 */
const emit = defineEmits<{
  (event: 'back-list'): void;
  (event: 'open-review'): void;
  (event: 'open-history'): void;
  (event: 'open-settings'): void;
}>();

const store = useScreenStore();
const clock = useClock(computed(() => store.opcStatus?.clock.offset_seconds ?? 0));
const router = useRouter();
const anchorVisible = ref(false);

/** 设置下拉菜单（T18）：模型管理 / 刀号标定各自打开正确的对话框 */
function onSettingsCommand(command: string) {
  if (command === 'model') emit('open-settings');
  else if (command === 'anchor') anchorVisible.value = true;
}

/** 保存标定 / 确认编号后：重连 WebSocket 拿新快照，reading / liveReading / prediction
 *  立即刷新，不等 OPC 周期（服务端也会立刻重推 live 与预测，这里兜底）。 */
async function onAnchorSaved() {
  store.resync();
  await store.loadOpcStatus();
  void store.loadSurface();
}

const currentFaceName = computed(() => {
  const face = store.faces.find((item) => item.id === store.faceId);
  return face?.name || store.faceId || '';
});

const selectableFaces = computed(() => store.faces.filter((face) => entryAllowed(face)));
const recognizerWarning = computed(() => {
  const face = store.faces.find((item) => item.id === store.faceId);
  return face?.recognizer?.warning || '';
});
const currentFaceId = computed({
  get: () => store.faceId,
  set: (id: string) => {
    if (!id || id === store.faceId) return;
    store.setFace(id);
    void router.replace(`/faces/${encodeURIComponent(id)}`);
  }
});

const opc = computed(() => store.opcStatus);
const opcText = computed(() => {
  if (!opc.value) return store.opcStatusError ? '状态不可用' : '状态读取中';
  if (opc.value.maintenance.paused) return '检修暂停';
  if (!opc.value.task_running) return '未运行';
  return opc.value.connected ? '已连接' : '未连接';
});
const opcClass = computed(() => ({
  off: Boolean(opc.value && !opc.value.connected && !opc.value.maintenance.paused),
  maintenance: Boolean(opc.value?.maintenance.paused),
  unknown: !opc.value
}));
const maintenanceBusy = ref(false);
const maintenanceText = computed(() => {
  const m = opc.value?.maintenance;
  if (!m) return '-';
  if (!m.enabled) return '未启用';
  const win = `${String(m.start_hour).padStart(2, '0')}:00–${String(m.end_hour).padStart(2, '0')}:00`;
  if (m.paused) return `检修暂停（${win}）`;
  if (m.manual_resume) return `已手动恢复（下次开始自动暂停）`;
  return `采集中（${win}）`;
});
const maintenanceAction = computed(() => {
  const m = opc.value?.maintenance;
  if (!m || !m.enabled) return '';
  if (m.paused) return '立即恢复采集';
  if (m.manual_resume) return '恢复自动暂停';
  return '';
});
function clockText(value: string | null) {
  if (!value) return '未同步';
  // 直接显示服务端/OPC 的墙上时间，避免浏览器时区二次转换。
  const match = value.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})/);
  return match ? `${match[1]} ${match[2]}` : value;
}
function offsetText(value: number | null) {
  if (value === null || value === undefined) return '-';
  return `${value > 0 ? '+' : ''}${Math.round(value)} 秒`;
}
async function toggleMaintenance() {
  const status = opc.value;
  if (!status) return;
  const action = status.maintenance.paused ? 'resume' : 'auto';
  maintenanceBusy.value = true;
  try {
    await api.setMaintenance(status.face_id, action);
    await store.loadOpcStatus();
    ElMessage.success(action === 'resume' ? '已恢复采集' : '已恢复自动检修');
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '操作失败');
  } finally {
    maintenanceBusy.value = false;
  }
}
const opcEndpoint = computed(() => {
  const status = opc.value;
  if (!status) return '-';
  return `${status.host || '-'}${status.port ? `:${status.port}` : ''}`;
});
const opcDeviceSummary = computed(() => {
  const status = opc.value;
  if (!status) return '-';
  const points = status.points.length ? status.points.join('/') : '压力测点';
  return `液压支架 ${status.device_count} 台、每台 ${status.point_count} 个压力测点（${points}）`;
});
/** 演示面：墙钟出刀间隔 + 业务时间里的刀间隔（算法看到的间隔） */
const demoText = computed(() => {
  const demo = opc.value?.demo;
  if (!demo) return '-';
  const hours = demo.interval_seconds / 3600;
  const mock = demo.mock_cut ? ` · mock 原表第 ${demo.mock_cut} 刀` : '';
  return `每 ${demo.cut_seconds} 秒一刀（业务时间每刀 ${hours.toFixed(2)} 小时）${mock}`;
});
const opcSourceText = computed(() => {
  const status = opc.value;
  if (!status) return '-';
  return status.tag === 'mock' ? 'OPC UA（mock/测试）' : 'OPC UA（现场）';
});

// ---------- 弹层里的“最近数据”小图：分钟曲线 / 最近几刀 ----------
/** 分钟级窗口与最近刀数：现场核对“是不是还在采、最近几刀压力多少”够用即可 */
const TREND_MINUTES = 180;
const TREND_CUTS = 12;
const trendMode = ref<'minutes' | 'cuts'>('minutes');
const trend = ref<OpcTrend | null>(null);
const trendLoading = ref(false);
const trendError = ref('');
const trendChartEl = ref<HTMLDivElement>();
const trendChart = useECharts(trendChartEl);
const opcVisible = ref(false);
let trendLoadedAt = 0;

function timeLabel(value?: string | null): string {
  if (!value) return '';
  const match = String(value).match(/(\d{2}):(\d{2})/);
  return match ? `${match[1]}:${match[2]}` : String(value);
}

const trendSummary = computed(() => {
  const data = trend.value;
  if (!data) return trendLoading.value ? '加载中…' : '暂无数据';
  if (trendMode.value === 'cuts') {
    if (!data.cuts.length) return '最近还没有已入库的刀';
    const peak = Math.max(...data.cuts.map((cut) => cut.max ?? 0));
    return `最近 ${data.cuts.length} 刀 · 峰值最高 ${fmt(peak, 1)} MPa · 最新 ${data.cuts[data.cuts.length - 1].cut_time || '-'}`;
  }
  if (!data.minutes.length) return '最近暂无分钟级采集记录';
  const peak = Math.max(...data.minutes.map((item) => item.max ?? 0));
  const first = data.minutes[0].minute;
  const last = data.minutes[data.minutes.length - 1].minute;
  return `近 ${data.minutes.length} 个采样点 · 峰值最高 ${fmt(peak, 1)} MPa · ${timeLabel(first)}–${timeLabel(last)}`;
});

function drawTrend() {
  if (!trendChartEl.value) return;
  const data = trend.value;
  const isCuts = trendMode.value === 'cuts';
  const cuts = data?.cuts ?? [];
  const minutes = data?.minutes ?? [];
  const points: Array<{ avg: number | null; max: number | null }> = isCuts ? cuts : minutes;
  if (!points.length) {
    trendChart.clear();
    return;
  }
  const xs = isCuts
    ? cuts.map((cut) => `#${cut.cut_no}`)
    : minutes.map((item) => timeLabel(item.minute));
  const axisStyle = { color: '#90caf9', fontSize: 8 };
  trendChart.setOption(
    {
      backgroundColor: 'transparent',
      grid: { left: 34, right: 8, top: 24, bottom: 20 },
      legend: {
        top: 0,
        right: 4,
        itemWidth: 14,
        itemHeight: 6,
        itemGap: 10,
        textStyle: { color: '#b0bec5', fontSize: 9 }
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: '#4fc3f7', type: 'dashed' } },
        formatter: (params: any | any[]) => {
          const items = Array.isArray(params) ? params : [params];
          if (!items.length) return '';
          const index = items[0]?.dataIndex ?? 0;
          const head = isCuts
            ? `第 ${cuts[index]?.cut_no ?? '-'} 刀 · ${cuts[index]?.cut_time || '时间未知'}`
            : `${minutes[index]?.minute ?? ''}`;
          const rows = items.map((item) => {
            const text = item?.value === null || item?.value === undefined
              ? '无效' : `${Number(item.value).toFixed(1)} MPa`;
            return `${item?.marker ?? ''}${item?.seriesName ?? ''}: <b>${text}</b>`;
          });
          return `${head}<br>${rows.join('<br>')}`;
        }
      },
      xAxis: {
        type: 'category',
        data: xs,
        axisLabel: { ...axisStyle, interval: 'auto', hideOverlap: true },
        axisTick: { show: false },
        axisLine: { lineStyle: { color: '#3a6ea5' } }
      },
      yAxis: {
        type: 'value',
        name: 'MPa',
        nameTextStyle: { color: '#90caf9', fontSize: 8 },
        nameGap: 4,
        min: 0,
        axisLabel: axisStyle,
        axisLine: { show: true, lineStyle: { color: '#3a6ea5' } },
        splitLine: { lineStyle: { color: '#1e3a5a', type: 'dashed' } }
      },
      series: [
        {
          name: '平均',
          type: 'line',
          symbol: 'none',
          data: points.map((point) => point.avg),
          lineStyle: { width: 1.6, color: '#4fc3f7' },
          areaStyle: { color: 'rgba(79,195,247,0.12)' }
        },
        {
          name: '峰值',
          type: 'line',
          symbol: 'none',
          data: points.map((point) => point.max),
          lineStyle: { width: 1.4, color: '#ffb300', type: 'dashed' }
        }
      ]
    },
    true
  );
  trendChart.resize();
}

async function loadTrend(force = false) {
  if (trendLoading.value) return;
  // 悬停会反复触发 show：15 秒内复用上一次结果，避免鼠标划过就请求
  if (!force && Date.now() - trendLoadedAt < 15000) return;
  trendLoading.value = true;
  trendError.value = '';
  try {
    trend.value = await api.fetchOpcTrend(TREND_MINUTES, TREND_CUTS);
    trendLoadedAt = Date.now();
    await nextTick();
    drawTrend();
  } catch (error) {
    trendError.value = error instanceof Error ? error.message : '最近数据加载失败';
  } finally {
    trendLoading.value = false;
  }
}

function onOpcShow() {
  opcVisible.value = true;
  void loadTrend();
}

// 切换“分钟曲线/最近几刀”或状态数据到达后重画；首次悬停时 opc 可能还没加载，
// 这里等容器真正渲染出来再初始化 ECharts。
watch(
  [trendMode, () => Boolean(opc.value)],
  () => nextTick(drawTrend)
);

// 新刀入库 / 新采集周期到达时，如果弹层正打开就顺带刷新小图
watch(
  () => [store.reading?.cut_no, store.liveReading?.at],
  () => {
    if (opcVisible.value) void loadTrend();
  }
);

// 切换工作面时清掉趋势复用窗口与旧面数据（T11）：15 秒复用不能跨面生效
watch(
  () => store.faceId,
  () => {
    trendLoadedAt = 0;
    trend.value = null;
    trendError.value = '';
  }
);

// OPC 连接状态每 5 秒刷新一次；切换工作面时 store.setFace 会立即拉一次。
let opcTimer: number | undefined;
onMounted(() => {
  opcTimer = window.setInterval(() => void store.loadOpcStatus(), 5000);
});
onUnmounted(() => window.clearInterval(opcTimer));

const reviewTitle = computed(() =>
  store.pendingBacklog
    ? `待处理 ${store.pendingCount} 刀，已超过积压阈值 ${store.pendingThreshold} 刀，训练将停在当前时间点`
    : '打开审核与模型管理'
);
</script>

<style scoped>
.header {
  height: 50px;
  background: linear-gradient(90deg, #070f1a 0%, #0c2848 40%, #0c2848 60%, #070f1a 100%);
  border-bottom: 1px solid #1a4a7a;
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0 24px;
  flex-shrink: 0;
  position: relative;
  overflow: hidden;
}

.header::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 10%;
  right: 10%;
  height: 1px;
  background: linear-gradient(90deg, transparent, #4fc3f7, transparent);
  box-shadow: 0 0 8px #4fc3f7;
}

.header h1 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 16px;
  color: #fff;
  letter-spacing: 0.5px;
  text-shadow: 0 0 12px rgba(79, 195, 247, 0.5);
  margin: 0;
  white-space: nowrap;
  flex: 0 0 auto;
}

.header h1 .system-title {
  flex: 0 0 auto;
}

.status-bar {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-shrink: 1;
  min-width: 0;
}

.face-select {
  width: 220px;
}

.back-btn {
  font-size: 12px;
  color: #90caf9;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #2b6ea8;
  background: rgba(18, 45, 77, 0.6);
}

.back-btn:hover,
.back-btn:focus {
  color: #fff;
  border-color: #4fc3f7;
  background: rgba(79, 195, 247, 0.2);
}

.face-name {
  max-width: 260px;
  padding: 2px 8px;
  border: 1px solid #2b6ea8;
  border-radius: 10px;
  background: rgba(18, 45, 77, 0.5);
  color: #cfe8ff;
  font-size: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.recog-warn {
  flex: 0 0 auto;
  padding: 2px 8px;
  border: 1px solid rgba(255, 145, 0, 0.45);
  border-radius: 9px;
  background: rgba(255, 145, 0, 0.1);
  color: #ffcc80;
  font-size: 10px;
  white-space: nowrap;
  cursor: help;
}

/* OPC 连接状态胶囊：绿=已连接，橙=未连接，灰=状态读取中 */
.opc-btn {
  font-family: inherit;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background 0.2s, border-color 0.2s, color 0.2s;
}

.opc-btn::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--screen-safe);
  box-shadow: 0 0 6px var(--screen-safe);
  flex-shrink: 0;
}

.opc-btn.off {
  color: var(--screen-warn);
  border-color: var(--screen-warn);
}

.opc-btn.off::before {
  background: var(--screen-warn);
  box-shadow: 0 0 6px var(--screen-warn);
}

.opc-btn.maintenance {
  color: #7fd4ff;
  border-color: #2b8fca;
}

.opc-btn.maintenance::before {
  background: #29b6f6;
  box-shadow: 0 0 6px #29b6f6;
}

.opc-btn.unknown {
  color: var(--screen-dim);
}

.opc-btn.unknown::before {
  background: var(--screen-dim);
  box-shadow: none;
}

.opc-btn:hover,
.opc-btn:focus-visible {
  background: rgba(79, 195, 247, 0.25);
  border-color: var(--screen-accent);
  outline: none;
}

.opc-panel {
  color: #cfe8ff;
  font-size: 12px;
  line-height: 1.6;
  max-height: calc(100vh - 90px);
  overflow-y: auto;
}

.opc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 6px;
}

.opc-face {
  color: #fff;
  font-size: 13px;
  font-weight: 600;
}

.opc-state {
  color: var(--screen-safe);
}

.opc-state.off {
  color: var(--screen-warn);
}

.opc-device {
  margin-bottom: 8px;
  padding: 6px 8px;
  border: 1px solid rgba(79, 195, 247, 0.2);
  border-radius: 6px;
  background: rgba(79, 195, 247, 0.08);
  color: #e6f4ff;
}

.opc-grid {
  display: grid;
  grid-template-columns: 76px 1fr;
  gap: 4px 8px;
}

.opc-grid .k {
  color: #7fa7c9;
}

.opc-grid .v {
  color: #d7e9f7;
  word-break: break-all;
}

.opc-grid .mono {
  font-family: var(--screen-mono);
}

.opc-error {
  margin-top: 8px;
  color: var(--screen-warn);
  word-break: break-all;
}

.opc-warning {
  margin-top: 8px;
  padding: 6px 8px;
  border: 1px solid rgba(255, 179, 0, 0.45);
  border-radius: 6px;
  background: rgba(255, 179, 0, 0.12);
  color: #ffcc80;
  word-break: break-all;
}

.opc-actions {
  margin-top: 10px;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* 弹层里的“最近数据”小图：分钟级 / 最近几刀 */
.opc-trend {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid rgba(79, 195, 247, 0.2);
}

.opc-trend-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.opc-trend-title {
  flex: 1;
  color: #e6f4ff;
  font-size: 12px;
  font-weight: 600;
}

.opc-trend-chart {
  width: 100%;
  height: 150px;
}

.opc-trend-meta {
  margin-top: 2px;
  color: #90caf9;
  font-size: 10px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.opc-grid .warn {
  color: #ffcc80;
}

.opc-empty {
  color: #9bb7cf;
}

.time-display {
  font-size: 13px;
  color: #90caf9;
  font-family: var(--screen-mono);
  white-space: nowrap;
}

.review-btn {
  font-size: 12px;
  color: #fff;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #4fc3f7;
  background: rgba(79, 195, 247, 0.15);
}

.history-btn {
  font-size: 12px;
  color: #90caf9;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #2b6ea8;
  background: rgba(18, 45, 77, 0.6);
}

.settings-btn {
  font-size: 12px;
  color: #90caf9;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #2b6ea8;
  background: rgba(18, 45, 77, 0.6);
}

.settings-btn:hover,
.settings-btn:focus {
  color: #fff;
  border-color: #4fc3f7;
  background: rgba(79, 195, 247, 0.2);
}

.history-btn:hover,
.history-btn:focus {
  color: #fff;
  border-color: #4fc3f7;
  background: rgba(79, 195, 247, 0.2);
}

.review-btn:hover,
.review-btn:focus {
  color: #fff;
  border-color: #4fc3f7;
  background: rgba(79, 195, 247, 0.3);
}

.review-btn.has-pending {
  border-color: #ff9100;
  background: rgba(255, 145, 0, 0.25);
}

/* 积压：常亮告警（不再闪烁，避免长期运行时的视觉干扰，但保持醒目） */
.review-btn.backlog {
  border-color: #ff1744;
  background: rgba(255, 23, 68, 0.3);
  color: #fff;
  font-weight: bold;
}

/* 窄屏（浏览器窗口较小时）压缩间距，保证标题和主要操作完整可见 */
@media (max-width: 1500px) {
  .header {
    padding: 0 16px;
  }

  .header h1 {
    font-size: 15px;
  }

  .status-bar {
    gap: 8px;
  }
}
</style>
