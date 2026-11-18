<template>
  <el-dialog
    v-model="visible"
    title="训练模型"
    width="min(640px, 94vw)"
    top="6vh"
    class="step-dialog"
    append-to-body
    :close-on-click-modal="false"
    @closed="stopPolling"
  >
    <div v-loading="loading" class="train-body">
      <div class="face-line">
        <span class="face-name">{{ detail?.profile.name || detail?.profile.id || faceId }}</span>
        <span class="muted">支架 {{ detail?.profile.n_supports ?? '-' }} 台 · 历史 {{ historyCuts }} 刀</span>
      </div>

      <div class="status-grid">
        <div class="status-card">
          <div class="k">训练器</div>
          <div class="v" :class="trainerTone">{{ trainer.running ? '运行中' : '未运行' }}</div>
          <div v-if="trainer.running" class="meta">队列 {{ trainer.queued }} · 运行 {{ trainer.running_jobs }}</div>
        </div>
        <div class="status-card">
          <div class="k">预测模型</div>
          <div class="v" :class="{ ok: allReady }">
            {{ !trainingLoaded ? '状态未知' : algorithmCount === 0 ? '未启用算法' : allReady ? '全部就绪' : `${readyCount}/${algorithmCount} 就绪` }}
          </div>
          <div v-if="missing.length" class="meta">未就绪：{{ missing.join('、') }}</div>
        </div>
      </div>

      <div class="algo-grid">
        <div v-for="row in algorithmRows" :key="row.name" class="algo-card" :class="{ ok: row.ready }">
          <div class="algo-name">{{ row.name }}</div>
          <div class="algo-state">{{ row.ready ? '已就绪' : row.reason || '未就绪' }}</div>
        </div>
      </div>

      <div class="mode-row">
        <span class="mode-label">训练方式</span>
        <el-radio-group v-model="parallelMode" size="small" :disabled="jobRunning">
          <el-radio-button :value="true">并行</el-radio-button>
          <el-radio-button :value="false">串行</el-radio-button>
        </el-radio-group>
        <span class="muted">
          {{ parallelMode ? '算法同时训练，受全局并发上限约束' : '同一工作面的算法逐个训练' }}
        </span>
      </div>

      <el-alert v-if="trainingLoaded && algorithmCount === 0" type="warning" :closable="false" show-icon>
        该工作面没有启用算法，请先在“算法参数”中启用后再训练。
      </el-alert>
      <el-alert v-else-if="!historyReady" type="warning" :closable="false" show-icon>
        请先在“导入历史数据”步骤把历史数据写入本地库，再开始训练。
      </el-alert>
      <el-alert v-else-if="missing.length && !jobRunning" type="warning" :closable="false" show-icon>
        <template v-if="trainer.running">
          {{ hasReady ? '部分算法未就绪，点击“重试未就绪算法”继续。' : '算法尚未就绪，点击“开始训练”继续。' }}
        </template>
        <template v-else>
          训练器未运行，请先点击“启动训练器”，再开始训练。
        </template>
      </el-alert>

      <div v-if="job" class="job-card" :class="jobTone">
        <div class="job-head">
          <span>{{ job.kind === 'recognizer' ? '识别模型训练' : '任务' }} #{{ job.id }}</span>
          <span class="job-status">{{ jobStatusText }}</span>
        </div>
        <el-progress :percentage="Math.round((job.progress || 0) * 100)" :stroke-width="8" />
        <div v-if="jobMessage" class="job-msg">{{ jobMessage }}</div>
      </div>
    </div>

    <template #footer>
      <div class="train-footer">
        <div class="footer-left">
          <el-button size="small" :title="closeTitle" @click="visible = false">
            {{ closeText }}
          </el-button>
        </div>
        <div class="footer-actions">
          <span v-if="showCancel" class="btn-wrap" :title="cancelTitle">
            <el-button
              size="small"
              type="warning"
              :loading="cancelling"
              :disabled="cancelPending"
              @click="cancelJob"
            >
              {{ cancelText }}
            </el-button>
          </span>
          <span v-if="showSecondary" class="btn-wrap" :title="secondaryTitle">
            <el-button
              size="small"
              link
              type="primary"
              :loading="retraining"
              :disabled="!historyReady || trainingBusy"
              @click="retrainAll"
            >
              全部重训
            </el-button>
          </span>
          <span v-if="showPrimary" class="btn-wrap primary-action" :title="primaryTitle">
            <el-button
              size="small"
              type="primary"
              :loading="primaryLoading"
              :disabled="primaryDisabled"
              @click="onPrimaryClick"
            >
              {{ primaryText }}
            </el-button>
          </span>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus';
import * as api from '@/api';
import type { FaceDetail, Job } from '@/api/types';
import { ALGORITHM_TEXT, algorithmShort } from '@/constants/screen';

const emit = defineEmits<{
  (event: 'saved', id: string): void;
}>();

const visible = ref(false);
const loading = ref(false);
const starting = ref(false);
const retraining = ref(false);
const startingTrainer = ref(false);
const cancelling = ref(false);
const faceId = ref('');
const detail = ref<FaceDetail | null>(null);
const trainer = ref({ running: false, queued: 0, running_jobs: 0 });
const job = ref<Job | null>(null);
const parallelMode = ref(false);

const historyCuts = computed(() => detail.value?.runtime?.db_max_cut ?? 0);
const historyReady = computed(() => historyCuts.value > 0);
const readyCount = ref(0);
const algorithmCount = ref(0);
const trainingLoaded = ref(false);
const missing = ref<string[]>([]);
const algorithmRows = ref<{ name: string; ready: boolean; reason?: string }[]>([]);
const hasReady = computed(() => readyCount.value > 0);
const allReady = computed(() => algorithmCount.value > 0 && readyCount.value >= algorithmCount.value);
const jobRunning = computed(() =>
  Boolean(job.value && ['queued', 'running', 'cancelling'].includes(job.value.status))
);
const trainingBusy = computed(() => starting.value || retraining.value);
const cancelPending = computed(
  () => cancelling.value || job.value?.status === 'cancelling'
);
const showCancel = computed(() => jobRunning.value);
const cancelText = computed(() => (cancelPending.value ? '取消中…' : '取消任务'));
const cancelTitle = computed(() =>
  cancelPending.value
    ? '正在取消，等待当前算法在检查点停止'
    : '取消当前训练任务'
);
const closeText = computed(() => (jobRunning.value ? '后台运行' : '关闭'));
const closeTitle = computed(() =>
  jobRunning.value ? '训练任务在后台继续，可回首页查看进度' : '关闭对话框'
);
const trainerTone = computed(() => ({
  ok: trainer.value.running,
  bad: !trainer.value.running && jobRunning.value
}));
const showPrimary = computed(() => !trainer.value.running || !jobRunning.value);
const showSecondary = computed(
  () => trainer.value.running && !jobRunning.value && hasReady.value
    && !allReady.value && algorithmCount.value > 0
);
const primaryText = computed(() => {
  if (!trainer.value.running) return '启动训练器';
  if (allReady.value) return '全部重训';
  if (hasReady.value) return '重试未就绪算法';
  return '开始训练';
});
const primaryTitle = computed(() => {
  if (!trainer.value.running) return '启动训练器进程，启动后才能提交训练任务';
  if (trainingLoaded.value && algorithmCount.value === 0) return '未启用算法，请先在“算法参数”中启用';
  if (!historyReady.value) return '请先在“导入历史数据”步骤把历史数据写入本地库';
  if (allReady.value) return '使用当前历史数据重新训练全部算法';
  if (hasReady.value) return '只重新训练尚未就绪的算法';
  return '开始训练全部算法';
});
const primaryDisabled = computed(() => {
  if (!trainer.value.running) return startingTrainer.value;
  return !historyReady.value || (trainingLoaded.value && algorithmCount.value === 0) || trainingBusy.value;
});
const primaryLoading = computed(() => {
  if (!trainer.value.running) return startingTrainer.value;
  if (allReady.value) return retraining.value;
  return starting.value;
});
const secondaryTitle = computed(() =>
  historyReady.value
    ? '重新训练全部算法（会覆盖现有模型）'
    : '请先在“导入历史数据”步骤把历史数据写入本地库'
);

const jobStatusText = computed(() => {
  const map: Record<string, string> = {
    queued: '排队中',
    running: '运行中',
    cancelling: '取消中',
    succeeded: '成功',
    failed: '失败',
    cancelled: '已取消',
    interrupted: '已中断'
  };
  return job.value ? map[job.value.status] || job.value.status : '';
});

const jobTone = computed(() => {
  const status = job.value?.status;
  if (status === 'succeeded') return 'ok';
  if (status === 'failed' || status === 'interrupted') return 'bad';
  return 'run';
});

/** 任务消息里的算法全称太长，展示时替换为短名（如 RF–LSTM） */
const jobMessage = computed(() => {
  let text = job.value?.message || '';
  for (const [name, full] of Object.entries(ALGORITHM_TEXT)) {
    if (full !== name) text = text.split(full).join(algorithmShort(name));
  }
  return text;
});

async function open(id: string) {
  visible.value = true;
  faceId.value = id;
  loading.value = true;
  job.value = null;
  detail.value = null;
  parallelMode.value = false;
  readyCount.value = 0;
  algorithmCount.value = 0;
  trainingLoaded.value = false;
  missing.value = [];
  algorithmRows.value = [];
  try {
    detail.value = await api.fetchFace(id);
    await Promise.all([loadTrainer(), loadLatestJob(), loadFaceTraining(), loadTrainingMode()]);
    const current = job.value as Job | null;
    const jobParallel = current?.params?.parallel;
    if (typeof jobParallel === 'boolean') {
      parallelMode.value = jobParallel;
    }
    if (current && ['queued', 'running', 'cancelling'].includes(current.status)) {
      startPolling();
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '工作面加载失败');
    visible.value = false;
  } finally {
    loading.value = false;
  }
}

async function loadTrainer() {
  try {
    const data = await api.fetchTrainer();
    trainer.value = { running: data.running, queued: data.queued, running_jobs: data.running_jobs };
  } catch {
    // 保留上一次状态
  }
}

/** 训练模型的入口既有整体初始化（bootstrap）也有单算法训练（train），都要展示。 */
const TRAIN_JOB_KINDS = new Set(['bootstrap', 'train']);
const ACTIVE_JOB_STATUS = ['queued', 'running', 'cancelling'];

/**
 * 同一工作面同一时刻只允许一个任务（含识别模型训练）。
 * 只要有进行中的任务就优先展示它，否则展示最近一次训练类任务，
 * 避免界面认为“没有任务”而服务端提示“已有任务”。
 */
async function loadLatestJob() {
  try {
    const jobs = await api.fetchJobs({ face: faceId.value, limit: 20 });
    job.value = jobs.find((item) => ACTIVE_JOB_STATUS.includes(item.status))
      || jobs.find((item) => TRAIN_JOB_KINDS.has(item.kind))
      || null;
  } catch {
    // 保留上一次状态
  }
}

/** 提交失败时核对服务端：若其实已有进行中的任务（冲突或界面状态过期），改为显示并跟踪它。 */
async function adoptRunningJob(): Promise<boolean> {
  await loadLatestJob();
  if (!jobRunning.value) return false;
  ElMessage.warning(`该工作面已有任务 #${job.value?.id} 正在进行，已切换为显示该任务`);
  startPolling();
  return true;
}

async function loadFaceTraining() {
  // /faces 列表带 training；详情接口没有，单独取一次。
  try {
    const faces = await api.fetchFaceList();
    const row = faces.find((item) => item.id === faceId.value);
    const training = row?.training;
    if (training) {
      readyCount.value = training.ready;
      algorithmCount.value = training.total;
      trainingLoaded.value = true;
      missing.value = [...training.missing];
      const selected = row?.algorithms || [];
      const readyMap = row?.prediction_ready || {};
      algorithmRows.value = selected.map((name) => ({
        name,
        ready: Boolean(readyMap[name]),
        reason: training.missing.includes(name) ? training.message || '' : ''
      }));
      return;
    }
    const selected = row?.algorithms || [];
    const ready = row?.prediction_ready || {};
    const names = selected.length ? selected : Object.keys(ready);
    algorithmCount.value = names.length;
    readyCount.value = names.filter((alg) => ready[alg]).length;
    trainingLoaded.value = true;
    missing.value = names.filter((alg) => !ready[alg]);
    algorithmRows.value = names.map((name) => ({ name, ready: Boolean(ready[name]) }));
  } catch {
    // 保留上一次状态
  }
}

async function loadTrainingMode() {
  try {
    const config = await api.fetchFaceConfig(faceId.value);
    const value = config.effective?.train?.parallel_training;
    if (typeof value === 'boolean') parallelMode.value = value;
  } catch {
    // 取不到时沿用默认串行
  }
}

async function startTrainer() {
  startingTrainer.value = true;
  try {
    await api.startTrainer();
    await loadTrainer();
    ElMessage.success('训练器已启动');
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '训练器启动失败');
  } finally {
    startingTrainer.value = false;
  }
}

function onPrimaryClick() {
  if (!trainer.value.running) {
    void startTrainer();
    return;
  }
  if (allReady.value) {
    void retrainAll();
    return;
  }
  void startTraining();
}

async function startTraining() {
  if (!detail.value) return;
  starting.value = true;
  try {
    const algorithms = missing.value.length
      ? [...missing.value]
      : [...(detail.value.profile.algorithms || [])];
    const result = await api.bootstrapFace(faceId.value, algorithms, true, parallelMode.value);
    job.value = result.job;
    // 首次训练时全部算法都“未就绪”，missing 不为空；只有已有就绪算法时才是补训未就绪的部分
    ElMessage.success(hasReady.value
      ? `已提交训练：${algorithms.length} 个未就绪算法`
      : `已提交训练：全部 ${algorithms.length} 个算法`);
    await Promise.all([loadTrainer(), loadFaceTraining()]);
    startPolling();
  } catch (error) {
    if (!(await adoptRunningJob())) {
      ElMessage.error(error instanceof Error ? error.message : '训练任务提交失败');
    }
  } finally {
    starting.value = false;
  }
}

async function retrainAll() {
  if (!detail.value || retraining.value) return;
  const algorithms = [...(detail.value.profile.algorithms || [])];
  if (!algorithms.length) {
    ElMessage.warning('该工作面没有启用算法，无法训练');
    return;
  }
  try {
    await ElMessageBox.confirm(
      `将使用当前历史数据重新训练全部 ${algorithms.length} 个算法，完成后覆盖现有模型。`,
      '全部重训',
      { type: 'warning', confirmButtonText: '开始训练' }
    );
  } catch {
    return;
  }
  retraining.value = true;
  try {
    const result = await api.bootstrapFace(faceId.value, algorithms, true, parallelMode.value);
    job.value = result.job;
    ElMessage.success('全部重训任务已提交');
    await Promise.all([loadTrainer(), loadFaceTraining()]);
    startPolling();
  } catch (error) {
    if (!(await adoptRunningJob())) {
      ElMessage.error(error instanceof Error ? error.message : '训练任务提交失败');
    }
  } finally {
    retraining.value = false;
  }
}

async function cancelJob() {
  if (!job.value) return;
  try {
    const queued = job.value.status === 'queued';
    await ElMessageBox.confirm(
      queued
        ? `确认取消排队中的任务 #${job.value.id}？`
        : `确认取消任务 #${job.value.id}？当前算法会在检查点停止。`,
      '取消任务',
      { type: 'warning', confirmButtonText: '取消任务', cancelButtonText: '继续运行' }
    );
  } catch {
    return;
  }
  cancelling.value = true;
  try {
    job.value = (await api.cancelJob(job.value.id)) as Job;
    ElMessage.success('已请求取消，当前算法会在检查点停止');
    await loadLatestJob();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '取消失败');
  } finally {
    cancelling.value = false;
  }
}

let timer: number | undefined;

function startPolling() {
  stopPolling();
  timer = window.setInterval(() => void poll(), 2000);
}

function stopPolling() {
  window.clearInterval(timer);
  timer = undefined;
}

async function poll() {
  if (!visible.value) return;
  await Promise.all([loadLatestJob(), loadTrainer()]);
  // 并行训练时四个算法独立完成；轮询期间同步刷新各算法就绪状态。
  if (jobRunning.value) await loadFaceTraining();
  if (!job.value) return;
  if (job.value.status === 'succeeded') {
    stopPolling();
    await loadFaceTraining();
    if (allReady.value) {
      ElMessage.success('训练完成，所有算法已就绪');
    } else {
      ElMessage.warning(`训练结束，仍有 ${missing.value.length} 个算法未就绪`);
    }
    emit('saved', faceId.value);
  } else if (['failed', 'cancelled', 'interrupted'].includes(job.value.status)) {
    stopPolling();
    await loadFaceTraining();
    emit('saved', faceId.value);
  }
}

onUnmounted(stopPolling);
defineExpose({ open });
</script>

<style scoped>
.train-body {
  max-height: 66vh;
  overflow-y: auto;
  padding-right: 4px;
}

.face-line {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--screen-border-soft);
}

.face-name {
  color: #fff;
  font-size: 15px;
  font-weight: 600;
}

.muted {
  color: var(--screen-dim);
  font-size: 11px;
}

.status-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin: 14px 0;
}

.status-card {
  padding: 10px 12px;
  border: 1px solid rgba(79, 195, 247, 0.18);
  border-radius: 8px;
  background: rgba(18, 45, 77, 0.45);
}

.status-card .k {
  color: #7fa7c9;
  font-size: 10px;
}

.status-card .v {
  margin-top: 5px;
  color: var(--screen-warn);
  font-size: 14px;
  font-weight: 600;
}

.status-card .v.ok {
  color: var(--screen-safe);
}

.status-card .v.bad {
  color: var(--screen-danger);
}

.status-card .meta {
  margin-top: 4px;
  color: #5f88ab;
  font-size: 10px;
}

.algo-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}

.mode-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 4px 0 12px;
  color: var(--screen-text);
  font-size: 12px;
}

.mode-label {
  color: #7fa7c9;
  font-size: 11px;
}

.algo-card {
  padding: 8px 10px;
  border: 1px solid rgba(255, 145, 0, 0.28);
  border-radius: 8px;
  background: rgba(30, 25, 10, 0.35);
}

.algo-card.ok {
  border-color: rgba(0, 230, 118, 0.32);
  background: rgba(6, 40, 24, 0.35);
}

.algo-name {
  color: #cfe8ff;
  font-size: 12px;
  font-weight: 600;
}

.algo-state {
  margin-top: 3px;
  color: #8fb0c8;
  font-size: 10px;
}

.job-card {
  margin: 12px 0;
  padding: 10px 12px;
  border: 1px solid rgba(79, 195, 247, 0.22);
  border-radius: 8px;
  background: rgba(8, 22, 38, 0.55);
}

.job-card.ok {
  border-color: rgba(0, 230, 118, 0.35);
}

.job-card.bad {
  border-color: rgba(255, 23, 68, 0.4);
}

.job-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--screen-text);
  font-size: 12px;
}

.job-status {
  color: var(--screen-accent);
}

.job-card.ok .job-status {
  color: var(--screen-safe);
}

.job-card.bad .job-status {
  color: var(--screen-danger);
}

.job-msg {
  margin-top: 6px;
  color: #8fc7ee;
  font-size: 11px;
  line-height: 1.6;
  word-break: break-all;
}

.train-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  width: 100%;
}

.footer-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.footer-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: auto;
}

.btn-wrap {
  display: inline-flex;
  align-items: center;
}

.btn-wrap .el-button {
  margin-left: 0;
}

@media (max-width: 560px) {
  .status-grid {
    grid-template-columns: 1fr;
  }

  .footer-actions {
    width: 100%;
  }

  .footer-actions .primary-action {
    flex: 1 1 100%;
  }

  .footer-actions .primary-action .el-button {
    width: 100%;
  }
}
</style>

<style>
.step-dialog.el-dialog {
  display: flex;
  flex-direction: column;
  max-height: 90vh;
  background: linear-gradient(180deg, #0a1f3d 0%, #070f1a 100%);
  border: 1px solid var(--screen-border);
  border-radius: 10px;
}

.step-dialog .el-dialog__header {
  border-bottom: 1px solid var(--screen-border-soft);
}

.step-dialog .el-dialog__title {
  color: var(--screen-accent);
  font-size: 15px;
}

.step-dialog .el-dialog__body {
  padding: 14px 18px;
  min-height: 0;
}

.step-dialog .el-dialog__footer {
  border-top: 1px solid var(--screen-border-soft);
  padding: 10px 18px;
}
</style>
