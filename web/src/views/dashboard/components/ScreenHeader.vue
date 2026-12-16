<template>
  <div class="header">
    <h1>
      <span class="system-title">液压支架立柱压力预测系统</span>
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
          <div v-if="opc.recognizer_error" class="opc-error">
            识别器判刀失败（不计刀，采集照常）：{{ opc.recognizer_error.message }}
            <small v-if="opc.recognizer_error.at">（{{ opc.recognizer_error.at }}）</small>
          </div>
          <div v-if="store.opcStatusError" class="opc-error">刷新失败：{{ store.opcStatusError }}</div>

          <div class="opc-actions">
            <el-button size="small" @click="rawDialogVisible = true">查看原始数据</el-button>
            <el-button v-if="maintenanceAction" size="small" :loading="maintenanceBusy" @click="toggleMaintenance">
              {{ maintenanceAction }}
            </el-button>
          </div>
        </div>
        <div v-else class="opc-panel opc-empty">
          {{ store.opcStatusError || '正在读取 OPC 状态…' }}
        </div>
      </el-popover>
      <el-button
        v-if="opc?.demo"
        size="small"
        class="demo-btn"
        title="回滚本轮 mock 演示数据并从头开始"
        :loading="demoResetting"
        @click="resetDemo"
      >
        重新演示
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
          title="数据审核、模型管理与刀号标定"
        >
          设置 ▾
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="review">数据审核</el-dropdown-item>
            <el-dropdown-item command="model">模型管理</el-dropdown-item>
            <el-dropdown-item command="anchor">刀号标定</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <span class="time-display">{{ clock.text }}</span>
    </div>
    <CutAnchorDialog v-model="anchorVisible" :face-id="store.faceId" @saved="onAnchorSaved" />
    <OpcRawDialog v-model="rawDialogVisible" :face-id="store.faceId" @saved="onAnchorSaved" />
  </div>
</template>

<script setup lang="ts">
import { ElLoading, ElMessage, ElMessageBox } from 'element-plus';
import { useRouter } from 'vue-router';
import * as api from '@/api';
import { entryAllowed } from '@/utils/faceState';
import { useScreenStore } from '@/store/modules/screen';
import { useClock } from '@/composables/useClock';
import CutAnchorDialog from './CutAnchorDialog.vue';
import OpcRawDialog from './OpcRawDialog.vue';

/**
 * 顶栏：系统标题 + 工作面名称/选择器 + OPC 状态 + 历史数据 / 设置下拉 + 时钟。
 * 只有一个工作面时直接显示名称，多于一个时才显示切换器。
 * “设置”是点击展开的下拉菜单（悬停展开会和 OPC 胶囊的悬停弹层打架）：
 * “数据审核”打开审核抽屉，“模型管理”打开模型管理对话框，“刀号标定”打开刀号标定对话框。
 * 顶栏不显示待处理数量：现场演示时避免引起误解；积压仍由告警流提示，数量在审核抽屉内查看。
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
const rawDialogVisible = ref(false);

/** 设置下拉菜单（T18）：数据审核 / 模型管理 / 刀号标定各自打开正确的抽屉或对话框 */
function onSettingsCommand(command: string) {
  if (command === 'review') emit('open-review');
  else if (command === 'model') emit('open-settings');
  else if (command === 'anchor') anchorVisible.value = true;
}

/** 保存标定后：重连 WebSocket 拿新快照，reading / liveReading / prediction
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
const demoResetting = ref(false);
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
/** 等 WebSocket 重连并收到新快照；超时也继续关闭遮罩，避免永久转圈。 */
async function waitForRealtime(timeoutMs = 1500) {
  const deadline = Date.now() + timeoutMs;
  while (!store.connected && Date.now() < deadline) {
    await new Promise((resolve) => window.setTimeout(resolve, 100));
  }
  // onopen 之后服务端还要下发 snapshot，留一帧让 store 写入图表数据。
  await new Promise((resolve) => window.setTimeout(resolve, 200));
}

async function resetDemo() {
  const status = opc.value;
  if (!status?.demo || demoResetting.value) return;
  const running = status.demo.mock_state === 'running';
  try {
    await ElMessageBox.confirm(
      `将停止当前回放，删除本轮演示产生的刀、预测和告警，保留历史数据和模型。${
        running ? '当前正在回放，将立即中断。' : ''
      }`,
      '重新演示',
      { type: 'warning', confirmButtonText: '重新演示' }
    );
  } catch {
    return;
  }
  const loading = ElLoading.service({
    lock: true,
    text: '正在准备演示环境…',
    background: 'rgba(0, 0, 0, 0.65)'
  });
  demoResetting.value = true;
  try {
    const res = await api.resetDemo(status.face_id);
    await store.loadOpcStatus();
    store.resync();
    await store.loadSurface();
    if (res.opc.error) {
      ElMessage.warning(
        `已重置到第 ${res.start_cut} 刀，但 OPC 采集异常：${res.opc.error}；请修复后重新进入大屏`
      );
      return;
    }
    try {
      const started = await api.startDemo(status.face_id);
      if (started.mock_state === 'out_of_range') {
        ElMessage.warning(`mock 回放范围不含第 ${started.start_cut} 刀，未开始出刀`);
      } else {
        ElMessage.success(`已从第 ${res.start_cut} 刀重新开始`);
      }
    } catch (error) {
      ElMessage.warning(
        `已重置到第 ${res.start_cut} 刀，但未能开始回放：${
          error instanceof Error ? error.message : 'mock 未连接'
        }`
      );
    }
    await store.loadOpcStatus();
    await waitForRealtime();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '重新演示失败');
  } finally {
    loading.close();
    demoResetting.value = false;
  }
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
  const stateLabels: Record<string, string> = {
    waiting: '等待开始',
    running: '回放中',
    finished: '已放完',
    out_of_range: '起始刀超出回放范围'
  };
  const state = demo.mock_state ? ` · mock ${stateLabels[demo.mock_state] ?? demo.mock_state}` : '';
  const mock = demo.mock_cut ? ` · mock 原表第 ${demo.mock_cut} 刀` : state;
  return `每 ${demo.cut_seconds} 秒一刀（业务时间每刀 ${hours.toFixed(2)} 小时）${mock}`;
});
const opcSourceText = computed(() => {
  const status = opc.value;
  if (!status) return '-';
  return status.tag === 'mock' ? 'OPC UA（mock/测试）' : 'OPC UA（现场）';
});

// OPC 连接状态每 5 秒刷新一次；切换工作面时 store.setFace 会立即拉一次。
let opcTimer: number | undefined;
onMounted(() => {
  opcTimer = window.setInterval(() => void store.loadOpcStatus(), 5000);
});
onUnmounted(() => window.clearInterval(opcTimer));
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

.history-btn {
  font-size: 12px;
  color: #90caf9;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #2b6ea8;
  background: rgba(18, 45, 77, 0.6);
}

.demo-btn {
  font-size: 12px;
  color: #ffcc80;
  padding: 3px 10px;
  height: 24px;
  border-radius: 10px;
  border: 1px solid #8d5a00;
  background: rgba(255, 179, 0, 0.12);
}

.demo-btn:hover,
.demo-btn:focus {
  color: #fff;
  border-color: #ffb300;
  background: rgba(255, 179, 0, 0.24);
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
