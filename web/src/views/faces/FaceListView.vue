<template>
  <div class="face-page">
    <PageHeader
      :serve-ok="serveOk"
      :restarting="restarting"
      :show-enter="faces.length > 0"
      :can-enter="readyFaces.length > 0"
      :entry-hint="entryHint"
      :ready-faces="readyFaces"
      :entry-face-id="entryFace?.id || ''"
      @restart="onRestart"
      @settings="openSettings()"
      @enter="onEnter"
    />

    <div class="page-body">
      <div v-if="bannerError" class="error-bar">
        <span class="error-text">{{ bannerError }}</span>
        <button type="button" class="error-retry" @click="refreshAll">重试</button>
      </div>

      <template v-if="showSkeleton">
        <div class="sec-head">
          <div class="sk-line w160"></div>
          <div class="sk-line w260"></div>
        </div>
        <div class="face-grid skeleton-grid" aria-hidden="true">
          <div v-for="i in 3" :key="i" class="sk-card">
            <div class="sk-line w60 h16"></div>
            <div class="sk-line w40"></div>
            <div class="sk-metrics">
              <span v-for="n in 4" :key="n"></span>
            </div>
            <div class="sk-chart"></div>
            <div class="sk-line w80"></div>
            <div class="sk-line w50"></div>
          </div>
        </div>
      </template>

      <EmptyGuide
        v-else-if="showEmpty"
        :checks="checks"
        @create="openNew"
      />

      <template v-else-if="faces.length">
        <div class="sec-head">
          <div class="sec-left">
            <h2 class="sec-title">工作面</h2>
            <span class="sec-sub">{{ sectionSub }}</span>
          </div>
        </div>

        <div class="face-grid" :class="{ few: faces.length < 3 }">
          <FaceCard
            v-for="face in faces"
            :key="face.id"
            :face="face"
            :warn-mpa="warnMpa"
            @action="onCardAction"
            @reconnect="onReconnect"
            @demo-reset="onDemoReset"
            @recognizer="onRecognizer"
            @algo="onAlgo"
            @export="onExport"
            @anchor="onAnchor"
            @delete="onDelete"
          />
        </div>

        <button type="button" class="add-card" @click="openNew">
          <span class="add-plus">+</span>
          <span class="add-title">新建工作面</span>
          <span class="add-desc">填写名称、支架数量与每刀推进；创建后按三步引导完成 OPC 连接、历史数据和训练模型。</span>
          <span class="add-action">去新建 →</span>
        </button>

        <OpsBand class="ops-slot" :jobs="jobs" :checks="checks" :faces="faces" />
      </template>
    </div>

    <FaceCreateDialog ref="createRef" @created="onCreated" />
    <FaceOpcDialog ref="opcRef" @saved="onStepSaved" />
    <FaceHistoryDialog
      ref="historyRef"
      @saved="onStepSaved"
      @ready="onHistoryReady"
    />
    <FaceTrainDialog ref="trainRef" @saved="onStepSaved" />
    <FaceRecognizerDialog ref="recognizerRef" @saved="onStepSaved" />
    <FaceAlgoDialog ref="algoRef" />
    <CutAnchorDialog v-model="anchorVisible" :face-id="anchorFaceId" @saved="onStepSaved" />
    <SettingsDialog v-model="settingsVisible" />

    <transition name="restart-fade">
      <div v-if="restartPhase" class="restart-mask" role="status" aria-live="polite">
        <div class="restart-card">
          <span class="restart-spinner" aria-hidden="true"></span>
          <div class="restart-title">正在重启 serve</div>
          <div class="restart-step">{{ restartText }}</div>
          <div class="restart-hint">请不要关闭页面，服务恢复后会自动刷新数据</div>
        </div>
      </div>
    </transition>
  </div>
</template>

<script setup lang="ts">
import { ElLoading, ElMessage, ElMessageBox } from 'element-plus';
import { useRouter } from 'vue-router';
import * as api from '@/api';
import type { FaceSummary, HealthStatus, Job, ProcessStatus, Settings } from '@/api/types';
import { entryAllowed, summarizeFaces, trainingActionLabel, type FaceNextAction } from '@/utils/faceState';
import FaceCreateDialog from './FaceCreateDialog.vue';
import EmptyGuide from './components/EmptyGuide.vue';
import FaceAlgoDialog from './components/FaceAlgoDialog.vue';
import CutAnchorDialog from '@/views/dashboard/components/CutAnchorDialog.vue';
import FaceCard from './components/FaceCard.vue';
import FaceHistoryDialog from './components/FaceHistoryDialog.vue';
import FaceOpcDialog from './components/FaceOpcDialog.vue';
import FaceRecognizerDialog from './components/FaceRecognizerDialog.vue';
import FaceTrainDialog from './components/FaceTrainDialog.vue';
import OpsBand from './components/OpsBand.vue';
import PageHeader from './components/PageHeader.vue';
import SettingsDialog from './components/SettingsDialog.vue';
import type { CheckItem } from './components/types';

interface TrainerInfo {
  running: boolean;
  queued: number;
  running_jobs: number;
  process: ProcessStatus | null;
}

const router = useRouter();
const faces = ref<FaceSummary[]>([]);
const loading = ref(true);
const error = ref('');
const lastUpdated = ref<number | null>(null);
const health = ref<HealthStatus | null>(null);
const healthError = ref('');
const trainer = ref<TrainerInfo | null>(null);
const jobs = ref<Job[]>([]);
const warnMpa = ref(35);
const settingsVisible = ref(false);
const reconnecting = ref<Record<string, boolean>>({});
const demoResetting = ref<Record<string, boolean>>({});
type RestartPhase = '' | 'requesting' | 'stopping' | 'starting' | 'finishing';
const restartPhase = ref<RestartPhase>('');
const restartElapsed = ref(0);
const restarting = computed(() => restartPhase.value !== '');
const restartText = computed(() => {
  switch (restartPhase.value) {
    case 'requesting':
      return '正在请求重启…';
    case 'stopping':
      return '正在停止当前服务…';
    case 'starting':
      return `正在等待服务启动（已等待 ${restartElapsed.value} 秒）…`;
    case 'finishing':
      return '服务已就绪，正在刷新数据…';
    default:
      return '';
  }
});
const retryNoticeShown = ref(false);
const createRef = ref<InstanceType<typeof FaceCreateDialog>>();
const opcRef = ref<InstanceType<typeof FaceOpcDialog>>();
const historyRef = ref<InstanceType<typeof FaceHistoryDialog>>();
const trainRef = ref<InstanceType<typeof FaceTrainDialog>>();
const recognizerRef = ref<InstanceType<typeof FaceRecognizerDialog>>();
const algoRef = ref<InstanceType<typeof FaceAlgoDialog>>();

const counts = computed(() => summarizeFaces(faces.value));
const readyFaces = computed(() => faces.value.filter((face) => entryAllowed(face)));
const entryFace = computed(
  () => readyFaces.value.find((face) => face.default) || readyFaces.value[0] || null
);
const entryHint = computed(() => {
  if (readyFaces.value.length) return '';
  if (!faces.value.length) return '暂无工作面';
  const training = faces.value.some(
    (face) =>
      face.training?.state === 'running' &&
      (face.training.ready ?? 0) < (face.training.total ?? 0)
  );
  if (training) return '正在训练，完成后可进入大屏';
  if (faces.value.some((face) => !face.loaded || face.restart_required)) {
    return '请先重启 serve 加载工作面';
  }
  const retry = faces.value.find((face) => face.training?.retryable);
  if (retry) {
    return retry.training?.state === 'not_started'
      ? '训练尚未开始，请在卡片上点击“开始训练”'
      : `训练未完成，请在卡片上点击“${trainingActionLabel(retry.training?.state)}”`;
  }
  return '暂无已完成训练的工作面';
});
const showSkeleton = computed(() => loading.value && faces.value.length === 0);
const showEmpty = computed(() => !loading.value && faces.value.length === 0 && !error.value);
const serveOk = computed(() => (healthError.value ? false : health.value?.ok ?? true));
const bannerError = computed(() => {
  if (error.value) return error.value;
  if (healthError.value) return `serve 健康检查失败：${healthError.value}`;
  return '';
});
const sectionSub = computed(() => {
  const time = lastUpdated.value ? formatClock(lastUpdated.value) : '—';
  return `${faces.value.length} 个工作面 · ${counts.value.connected} 个在线 · ${time} 刷新`;
});

const checks = computed<CheckItem[]>(() => {
  const noFaces = !loading.value && faces.value.length === 0;
  const trainerRunning = trainer.value?.running === true;
  return [
    {
      key: 'serve',
      name: 'serve',
      ok: Boolean(health.value?.ok) && !healthError.value,
      text: healthError.value ? '未响应' : health.value?.ok ? '运行中' : '读取中',
      meta: health.value?.pid
        ? `pid ${health.value.pid} · ${health.value.boot_id}`
        : health.value?.boot_id || '状态未知'
    },
    {
      key: 'trainer',
      name: '训练器',
      ok: noFaces ? true : trainerRunning,
      text: !trainer.value
        ? '读取中'
        : noFaces
          ? trainerRunning
            ? '待命'
            : '未启动'
          : trainerRunning
            ? '运行中'
            : '已停止',
      meta: noFaces
        ? '暂无工作面'
        : trainer.value
          ? `${trainer.value.running_jobs ?? 0} 个任务 · 队列 ${trainer.value.queued ?? 0}`
          : '—'
    },
    {
      key: 'data',
      name: '数据目录',
      ok: health.value?.data_writable === true,
      text: health.value
        ? health.value.data_writable === true
          ? '可写'
          : health.value.data_writable === false
            ? '不可写'
            : '—'
        : '读取中',
      meta: `${health.value?.data_dir || 'var/faces'} · 剩余 ${health.value?.data_free_gb ?? '—'} GB`
    }
  ];
});

function formatClock(value: number) {
  const d = new Date(value);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

let failureNotified = false;

async function loadFaces(silent = false) {
  lastFaceLoadAt = Date.now();
  if (!silent) loading.value = true;
  try {
    faces.value = await api.fetchFaceList();
    lastUpdated.value = Date.now();
    error.value = '';
    failureNotified = false;
    maybeNotifyTraining();
  } catch (e) {
    const message = e instanceof Error ? e.message : '工作面列表加载失败';
    error.value = message;
    if (!failureNotified) {
      ElMessage.error(message);
      failureNotified = true;
    }
  } finally {
    loading.value = false;
  }
}

async function loadHealth() {
  lastHealthLoadAt = Date.now();
  try {
    health.value = await api.fetchHealth();
    healthError.value = '';
  } catch (e) {
    health.value = null;
    healthError.value = e instanceof Error ? e.message : '健康检查失败';
  }
}

async function loadOps() {
  const [trainerResult, jobsResult, settingsResult] = await Promise.allSettled([
    api.fetchTrainer(),
    api.fetchJobs({ limit: 5 }),
    api.fetchSettings()
  ]);
  if (trainerResult.status === 'fulfilled') trainer.value = trainerResult.value;
  if (jobsResult.status === 'fulfilled') jobs.value = jobsResult.value;
  if (settingsResult.status === 'fulfilled') {
    const settings = settingsResult.value as Settings;
    if (typeof settings.warn_mpa === 'number') warnMpa.value = settings.warn_mpa;
  }
}

async function refreshAll() {
  await Promise.allSettled([loadFaces(), loadHealth(), loadOps()]);
}

function openNew() {
  createRef.value?.open();
}

function openSettings() {
  settingsVisible.value = true;
}

function onCardAction(face: FaceSummary, action: FaceNextAction) {
  if (action === 'opc') {
    opcRef.value?.open(face.id);
  } else if (action === 'history') {
    historyRef.value?.open(face.id);
  } else if (action === 'train') {
    trainRef.value?.open(face.id);
  } else if (action === 'restart') {
    if (!face.source_configured) {
      ElMessage.info('请先完成 OPC 配置，再重启 serve 加载工作面');
      opcRef.value?.open(face.id);
    } else {
      onRestart();
    }
  }
}

function onAlgo(face: FaceSummary) {
  algoRef.value?.open(face.id);
}

function onRecognizer(face: FaceSummary) {
  recognizerRef.value?.open(face.id, face.name || face.id);
}

const anchorVisible = ref(false);
const anchorFaceId = ref('');

function onAnchor(face: FaceSummary) {
  anchorFaceId.value = face.id;
  anchorVisible.value = true;
}

async function onExport(face: FaceSummary) {
  try {
    await api.exportCuts(face.id);
    ElMessage.success('已导出逐刀表');
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '导出失败');
  }
}

function onEnter(id: string) {
  void router.push(`/faces/${encodeURIComponent(id)}`);
}

function maybeNotifyTraining() {
  if (retryNoticeShown.value) return;
  const pending = faces.value.filter(
    (face) => face.history_imported && face.training?.retryable
  );
  if (!pending.length) return;
  retryNoticeShown.value = true;
  // 按状态给出卡片上实际的按钮名：刚导入历史是“开始训练”，失败/取消才是“重新训练”。
  const labels = [...new Set(pending.map((face) => trainingActionLabel(face.training?.state)))];
  const notStarted = pending.every((face) => face.training?.state === 'not_started');
  const head = notStarted
    ? `有 ${pending.length} 个工作面尚未开始训练`
    : `有 ${pending.length} 个工作面训练未完成`;
  ElMessage.warning(`${head}，请在卡片上点击${labels.map((label) => `“${label}”`).join('或')}`);
}

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

async function waitForServe(prevBoot: string, startedAt: number) {
  const timeoutMs = 60000;
  let sawDown = false;
  while (Date.now() - startedAt < timeoutMs) {
    await sleep(1000);
    try {
      const status = await api.fetchHealth();
      if (prevBoot ? status.boot_id && status.boot_id !== prevBoot : sawDown) {
        return;
      }
    } catch {
      if (!sawDown) {
        sawDown = true;
        restartPhase.value = 'starting';
      }
    }
  }
  throw new Error('重启超时：请手动刷新页面，或检查 serve 窗口是否报错');
}

async function onReconnect(face: FaceSummary) {
  if (reconnecting.value[face.id]) return;
  reconnecting.value = { ...reconnecting.value, [face.id]: true };
  try {
    await api.reconnectOpc(face.id);
    ElMessage.success('已请求重连 OPC，正在连接…');
    await loadFaces(true);
    window.setTimeout(() => void loadFaces(true), 2000);
    window.setTimeout(() => void loadFaces(true), 5000);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '重连 OPC 失败');
  } finally {
    reconnecting.value = { ...reconnecting.value, [face.id]: false };
  }
}

async function onDemoReset(face: FaceSummary) {
  if (demoResetting.value[face.id]) return;
  const running = face.demo?.mock_state === 'running';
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
  demoResetting.value = { ...demoResetting.value, [face.id]: true };
  try {
    const res = await api.resetDemo(face.id);
    ElMessage.success(`已重置到第 ${res.start_cut} 刀，进入大屏后开始`);
    await refreshAll();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '重新演示失败');
  } finally {
    loading.close();
    demoResetting.value = { ...demoResetting.value, [face.id]: false };
  }
}

async function onRestart() {
  try {
    await ElMessageBox.confirm('将重启 serve，所有工作面的采集和任务都会短暂中断。', '重启 serve', {
      type: 'warning',
      confirmButtonText: '重启'
    });
  } catch {
    return;
  }

  const prevBoot = health.value?.boot_id || '';
  const startedAt = Date.now();
  restartElapsed.value = 0;
  restartPhase.value = 'requesting';
  const ticker = window.setInterval(() => {
    restartElapsed.value = Math.round((Date.now() - startedAt) / 1000);
  }, 1000);

  try {
    const result = await api.requestServeRestart('face-list');
    restartPhase.value = 'stopping';
    await waitForServe(prevBoot || result.boot_id || '', startedAt);
    restartPhase.value = 'finishing';
    await refreshAll();
    ElMessage.success('serve 已重启');
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '重启失败');
  } finally {
    window.clearInterval(ticker);
    restartPhase.value = '';
  }
}

function onDelete(face: FaceSummary) {
  const name = face.name || face.id;
  ElMessageBox.confirm(
    `将删除工作面「${name}」的配置、业务库、预测模型版本、该面训练的识别模型、识别 state 和日志，且不可恢复。`,
    '删除工作面',
    { type: 'warning', confirmButtonText: '继续' }
  )
    .then(() =>
      ElMessageBox.confirm('请确认没有排队/运行中的任务。删除后所有关联数据都会清空，确认继续？', '再次确认', {
        type: 'error',
        confirmButtonText: '删除全部数据',
        cancelButtonText: '取消'
      })
    )
    .then(async () => {
      await api.deleteFace(face.id, true);
      ElMessage.success('已删除工作面及关联数据');
      await refreshAll();
    })
    .catch((e) => {
      if (e instanceof Error) {
        ElMessage.error(
          e.message.includes('任务')
            ? '该工作面还有排队/运行中的任务，请先在训练步骤中取消任务，再删除'
            : e.message
        );
      }
    });
}

function onCreated(id: string) {
  void refreshAll();
  ElMessage.success('已创建工作面，请继续配置 OPC');
  if (id) window.setTimeout(() => opcRef.value?.open(id), 300);
}

function onStepSaved() {
  void refreshAll();
}

function onHistoryReady(id: string) {
  void refreshAll();
  if (id) window.setTimeout(() => trainRef.value?.open(id), 200);
}

let faceTimer: number | undefined;
let opsTimer: number | undefined;
const FACE_POLL_MS = 15000;
const FAST_POLL_MS = 3000;
const RECONNECT_POLL_MS = 5000;
const HEALTH_POLL_MS = 15000;
let lastFaceLoadAt = 0;
let lastHealthLoadAt = 0;

const trainingActive = computed(() =>
  faces.value.some((face) => face.training?.state === 'running')
);

const disconnectedActive = computed(() =>
  faces.value.some(
    (face) =>
      face.loaded &&
      face.source_configured &&
      !face.connected &&
      !face.maintenance_paused
  )
);

function onVisibility() {
  if (document.visibilityState === 'visible' && !restarting.value) void refreshAll();
}

onMounted(() => {
  void refreshAll();
  // 空闲时按 15 秒刷新；训练中 3 秒、OPC 未连接时 5 秒，后台进度和重连状态不用等下一轮。
  faceTimer = window.setInterval(() => {
    if (document.visibilityState !== 'visible' || restarting.value) return;
    const now = Date.now();
    const facePoll = trainingActive.value
      ? FAST_POLL_MS
      : disconnectedActive.value
        ? RECONNECT_POLL_MS
        : FACE_POLL_MS;
    if (now - lastFaceLoadAt >= facePoll) void loadFaces(true);
    if (now - lastHealthLoadAt >= HEALTH_POLL_MS) void loadHealth();
  }, FAST_POLL_MS);
  opsTimer = window.setInterval(() => {
    if (document.visibilityState !== 'visible' || restarting.value) return;
    void loadOps();
  }, 30000);
  document.addEventListener('visibilitychange', onVisibility);
});

onUnmounted(() => {
  window.clearInterval(faceTimer);
  window.clearInterval(opsTimer);
  document.removeEventListener('visibilitychange', onVisibility);
});
</script>

<style scoped>
.face-page {
  position: relative;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  color: var(--screen-text);
  background: linear-gradient(160deg, #081726 0%, #060d18 45%, #04080e 100%);
}

.face-page::before {
  content: '';
  position: absolute;
  inset: 0;
  pointer-events: none;
  background-image: linear-gradient(rgba(79, 195, 247, 0.045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(79, 195, 247, 0.045) 1px, transparent 1px);
  background-size: 48px 48px;
  mask-image: radial-gradient(circle at 50% 20%, #000 0%, transparent 78%);
}

.page-body {
  position: relative;
  z-index: 1;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 1840px;
  margin: 0 auto;
  padding: 20px 40px 20px;
  overflow-y: auto;
}

.error-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
  padding: 9px 14px;
  border: 1px solid rgba(255, 23, 68, 0.45);
  border-radius: 8px;
  background: rgba(255, 23, 68, 0.1);
  color: #ff9aa2;
  font-size: 12px;
  flex: 0 0 auto;
}

.error-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.error-retry {
  border: 1px solid var(--screen-danger);
  border-radius: 6px;
  background: rgba(255, 23, 68, 0.12);
  color: #ff9aa2;
  font-family: inherit;
  font-size: 11px;
  padding: 3px 10px;
  cursor: pointer;
  white-space: nowrap;
}

.error-retry:hover,
.error-retry:focus-visible {
  color: #fff;
  background: rgba(255, 23, 68, 0.25);
  outline: none;
}

.sec-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  margin: 22px 0 11px;
  flex: 0 0 auto;
}

.sec-left {
  display: flex;
  align-items: baseline;
  gap: 14px;
  min-width: 0;
}

.sec-title {
  margin: 0;
  font-size: 18px;
  letter-spacing: 0.5px;
  color: var(--screen-text);
  white-space: nowrap;
}

.sec-sub {
  font-size: 11px;
  color: #6f97b8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.face-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  grid-auto-rows: minmax(min-content, auto);
  gap: 16px;
  flex: 1 0 auto;
  min-height: 400px;
}

@media (min-width: 1441px) {
  .face-grid {
    grid-auto-rows: minmax(min-content, 1fr);
  }
}

.face-grid.few {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.add-card {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  flex: 0 0 auto;
  width: 100%;
  min-width: 0;
  margin-top: 12px;
  padding: 8px 16px;
  border: 1px dashed rgba(79, 195, 247, 0.28);
  border-radius: 10px;
  background: rgba(9, 24, 40, 0.42);
  color: var(--screen-dim);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.18s, background 0.18s;
}

.add-card:hover,
.add-card:focus-visible {
  border-color: var(--screen-accent);
  background: rgba(18, 45, 77, 0.5);
  outline: none;
  box-shadow: 0 0 0 2px rgba(79, 195, 247, 0.2);
}

.add-plus {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: 1px solid rgba(79, 195, 247, 0.45);
  border-radius: 8px;
  background: rgba(79, 195, 247, 0.1);
  color: var(--screen-accent);
  font-size: 17px;
  line-height: 1;
  flex: 0 0 auto;
}

.add-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--screen-text);
  white-space: nowrap;
}

.add-desc {
  max-width: 620px;
  font-size: 11px;
  line-height: 1.6;
  color: #7fa7c9;
}

.add-action {
  margin-left: 8px;
  color: var(--screen-accent);
  font-size: 11px;
  white-space: nowrap;
}

.ops-slot {
  flex: 0 0 auto;
  margin-top: 16px;
}

.btn {
  font-family: inherit;
  font-size: 12px;
  border-radius: 8px;
  padding: 7px 14px;
  border: 1px solid rgba(79, 195, 247, 0.42);
  background: rgba(79, 195, 247, 0.1);
  color: var(--screen-accent);
  cursor: pointer;
  margin-top: 4px;
}

.btn:hover,
.btn:focus-visible {
  background: rgba(79, 195, 247, 0.2);
  outline: none;
  box-shadow: 0 0 0 2px rgba(79, 195, 247, 0.35);
}

.sk-line {
  height: 10px;
  border-radius: 5px;
  background: linear-gradient(90deg, rgba(79, 195, 247, 0.1), rgba(79, 195, 247, 0.22), rgba(79, 195, 247, 0.1));
  background-size: 200% 100%;
  animation: shimmer 1.4s linear infinite;
}

.sk-line.w160 {
  width: 160px;
}

.sk-line.w260 {
  width: 260px;
}

.sk-line.w60 {
  width: 60%;
}

.sk-line.w40 {
  width: 40%;
}

.sk-line.w80 {
  width: 80%;
}

.sk-line.w50 {
  width: 50%;
}

.sk-line.h16 {
  height: 16px;
}

.skeleton-grid .sk-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 17px;
  border: 1px solid rgba(79, 195, 247, 0.18);
  border-radius: 10px;
  background: rgba(9, 24, 40, 0.65);
}

.sk-metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 1px;
  height: 52px;
  border-radius: 8px;
  background: rgba(79, 195, 247, 0.14);
  overflow: hidden;
}

.sk-metrics span {
  background: rgba(9, 26, 44, 0.92);
}

.sk-chart {
  flex: 1;
  min-height: 96px;
  border-radius: 8px;
  background: linear-gradient(90deg, rgba(79, 195, 247, 0.06), rgba(79, 195, 247, 0.14), rgba(79, 195, 247, 0.06));
  background-size: 200% 100%;
  animation: shimmer 1.4s linear infinite;
}

@keyframes shimmer {
  from {
    background-position: 200% 0;
  }

  to {
    background-position: -200% 0;
  }
}

@media (max-width: 1440px) {
  .page-body {
    padding: 18px 24px 22px;
  }

  .face-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 1100px) {
  .page-body {
    padding: 14px 16px 18px;
  }

  .face-grid {
    grid-template-columns: 1fr;
    min-height: 0;
  }

  .sec-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
}

.restart-mask {
  position: absolute;
  inset: 0;
  z-index: 4000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(4, 8, 14, 0.82);
  backdrop-filter: blur(3px);
}

.restart-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  min-width: 280px;
  padding: 26px 36px;
  border: 1px solid rgba(79, 195, 247, 0.35);
  border-radius: 12px;
  background: linear-gradient(180deg, #0a1f3d 0%, #070f1a 100%);
  box-shadow: 0 0 40px rgba(79, 195, 247, 0.18);
  text-align: center;
}

.restart-spinner {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 3px solid rgba(79, 195, 247, 0.2);
  border-top-color: var(--screen-accent);
  animation: restart-spin 0.9s linear infinite;
}

.restart-title {
  color: var(--screen-accent);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 1px;
}

.restart-step {
  color: var(--screen-text);
  font-size: 12px;
}

.restart-hint {
  color: var(--screen-dim);
  font-size: 11px;
}

.restart-fade-enter-active,
.restart-fade-leave-active {
  transition: opacity 0.2s ease;
}

.restart-fade-enter-from,
.restart-fade-leave-to {
  opacity: 0;
}

@keyframes restart-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
