<template>
  <el-dialog
    v-model="visible"
    title="识别模型"
    width="min(720px, 94vw)"
    top="6vh"
    class="step-dialog"
    append-to-body
    :close-on-click-modal="false"
    @closed="stopPolling"
  >
    <div v-loading="loading" class="recognizer-body">
      <div class="face-line">
        <span class="face-name">{{ faceName || faceId }}</span>
        <span class="muted">{{ status?.current.face || '—' }} ·
          {{ status?.current.n_supports ?? '—' }} 架</span>
      </div>

      <el-alert v-if="status && status.trainable === false" type="info" :closable="false" show-icon>
        {{ status.current.title || status.current.recognizer }} 无需识别模型训练
        （{{ status.message || '该识别器没有模型' }}）。
      </el-alert>

      <div v-if="status?.progress" class="status-grid">
        <div class="status-card">
          <div class="k">当前使用</div>
          <div class="v ok">
            {{ status?.current.source === 'face'
              ? `面模型 ${status?.current.version}`
              : status?.current.source === 'none'
                ? '无模型'
                : `内置模型 · ${status?.current.recognizer ?? ''}` }}
          </div>
          <div class="meta">{{ status?.current.trained_period || '交付模型' }}</div>
        </div>
        <div class="status-card">
          <div class="k">训练门槛</div>
          <div class="v" :class="{ ok: status?.progress?.ready }">
            {{ status?.progress?.ready ? '已达到' : '数据不足' }}
          </div>
          <div class="meta">{{ progressText }}</div>
        </div>
      </div>

      <el-alert v-if="status?.current.warning" type="warning" :closable="false" show-icon>
        {{ status.current.warning }}
      </el-alert>

      <el-alert v-if="status?.progress?.small_sample" type="info" :closable="false" show-icon>
        已确认刀数不足 {{ status.progress.warn_below_cuts }} 刀，训练结果标注“样本偏少，结论仅供参考”。
      </el-alert>

      <div v-if="job" class="job-card" :class="jobTone">
        <div class="job-head">
          <span>训练任务 #{{ job.id }}</span>
          <span class="job-status">{{ jobStatusText }}</span>
        </div>
        <el-progress :percentage="Math.round((job.progress || 0) * 100)" :stroke-width="8" />
        <div v-if="job.message" class="job-msg">{{ job.message }}</div>
      </div>

      <div v-if="status?.trainable !== false" class="version-head">
        <span>版本列表</span>
        <span class="muted">保留最近 {{ status?.keep_versions ?? 5 }} 个 + 当前启用版本</span>
      </div>
      <el-table v-if="status?.trainable !== false" :data="status?.versions || []" size="small" empty-text="还没有按面训练的识别模型">
        <el-table-column prop="version" label="版本" width="90" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <span :class="['tag', row.active ? 'active' : row.status]">
              {{ row.active ? '启用中' : row.status === 'candidate' ? '候选' : '已归档' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="训练时间" width="160" />
        <el-table-column label="回放对比（新 / 当前）" min-width="190">
          <template #default="{ row }">
            <span v-if="row.replay?.candidate" class="mono">
              {{ replayText(row.replay) }}
            </span>
            <span v-else-if="row.replay?.error" class="muted">回放失败</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button
              v-if="row.ready && !row.active"
              link
              type="primary"
              size="small"
              :disabled="jobRunning"
              @click="activate(row.version)"
            >
              启用
            </el-button>
            <span v-else-if="row.active" class="muted">当前</span>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="status?.trainable !== false" class="hint">
        新模型训练完成后是“候选”，不会自动替换当前模型；请先看回放对比，再手动启用。
      </div>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button
          size="small"
          :disabled="!canRollback || jobRunning"
          @click="backToBuiltin"
        >
          回退内置模型
        </el-button>
        <div class="right">
          <el-button size="small" @click="visible = false">关闭</el-button>
          <el-button
            size="small"
            type="primary"
            :loading="starting"
            :disabled="!canTrain || jobRunning"
            @click="startTraining"
          >
            开始训练
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus';
import * as api from '@/api';
import type { Job, RecognizerStatus } from '@/api/types';

const emit = defineEmits<{
  (event: 'saved', id: string): void;
}>();

const visible = ref(false);
const loading = ref(false);
const starting = ref(false);
const faceId = ref('');
const faceName = ref('');
const status = ref<RecognizerStatus | null>(null);
const job = ref<Job | null>(null);

const jobRunning = computed(() =>
  Boolean(job.value && ['queued', 'running', 'cancelling'].includes(job.value.status))
);
const canTrain = computed(() => Boolean(status.value?.progress?.ready));
const canRollback = computed(() => status.value?.current.source === 'face');
const progressText = computed(() => {
  const p = status.value?.progress;
  if (!p) return '读取中';
  const missing: string[] = [];
  if (p.missing_cuts > 0) missing.push(`${p.missing_cuts} 刀`);
  if (p.missing_days > 0) missing.push(`${p.missing_days} 天`);
  const tail = missing.length ? `（还差 ${missing.join('、')}）` : '';
  return `已确认 ${p.confirmed_cuts}/${p.min_cuts} 刀 · 有效数据 ${p.days}/${p.min_days} 天${tail}`;
});
const jobStatusText = computed(() => {
  const map: Record<string, string> = {
    queued: '排队中',
    running: '训练中',
    cancelling: '取消中',
    succeeded: '完成',
    failed: '失败',
    cancelled: '已取消',
    interrupted: '已中断'
  };
  return job.value ? map[job.value.status] || job.value.status : '';
});
const jobTone = computed(() => {
  const value = job.value?.status;
  if (value === 'succeeded') return 'ok';
  if (value === 'failed' || value === 'interrupted') return 'bad';
  return 'run';
});

function replayText(replay: Record<string, unknown>) {
  const candidate = replay.candidate as { matched?: number; extra?: number; missed?: number;
    recall?: number | null; precision?: number | null } | undefined;
  const current = replay.current as typeof candidate;
  if (!candidate) return '—';
  const fmt = (row: typeof candidate | undefined) => row
    ? `命中 ${row.matched ?? 0}，误检 ${row.extra ?? 0}，漏检 ${row.missed ?? 0}`
    : '—';
  return `新：${fmt(candidate)} ｜ 当前：${fmt(current)}`;
}

async function open(id: string, name = '') {
  visible.value = true;
  faceId.value = id;
  faceName.value = name;
  job.value = null;
  loading.value = true;
  try {
    await refresh();
    job.value = status.value?.job || null;
    if (jobRunning.value) startPolling();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '识别模型状态加载失败');
    visible.value = false;
  } finally {
    loading.value = false;
  }
}

async function refresh() {
  status.value = await api.fetchFaceRecognizer(faceId.value);
}

async function startTraining() {
  if (!canTrain.value) return;
  starting.value = true;
  try {
    const result = await api.trainFaceRecognizer(faceId.value);
    job.value = result.job;
    ElMessage.success('识别模型训练任务已提交');
    startPolling();
    emit('saved', faceId.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '训练任务提交失败');
  } finally {
    starting.value = false;
  }
}

async function activate(version: string) {
  try {
    await ElMessageBox.confirm(
      `启用 ${version} 后，OPC 循环会在下一个判断周期边界热加载新模型；识别状态和刀号会沿用。`,
      '启用识别模型',
      { type: 'warning', confirmButtonText: '启用' }
    );
  } catch {
    return;
  }
  try {
    await api.activateFaceRecognizer(faceId.value, version);
    ElMessage.success(`已启用 ${version}，等待下一个判断周期生效`);
    await refresh();
    emit('saved', faceId.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '启用失败');
  }
}

async function backToBuiltin() {
  const builtin = status.value?.current?.recognizer;
  const label = builtin ? `内置 ${builtin}` : '内置模型';
  try {
    await ElMessageBox.confirm(
      `将回退到${label}；当前按面模型版本保留，可随时重新启用。`,
      '回退内置模型',
      { type: 'warning', confirmButtonText: '回退' }
    );
  } catch {
    return;
  }
  try {
    await api.useBuiltinRecognizer(faceId.value);
    ElMessage.success('已回退到内置模型，等待下一个判断周期生效');
    await refresh();
    emit('saved', faceId.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '回退失败');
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
  try {
    await refresh();
    job.value = status.value?.job || job.value;
  } catch {
    return;
  }
  if (!job.value) return;
  if (['succeeded', 'failed', 'cancelled', 'interrupted'].includes(job.value.status)) {
    stopPolling();
    if (job.value.status === 'succeeded') {
      ElMessage.success(job.value.message || '训练完成，候选模型等待启用');
    }
    emit('saved', faceId.value);
  }
}

onUnmounted(stopPolling);
defineExpose({ open });
</script>

<style scoped>
.recognizer-body {
  max-height: 68vh;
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

.status-card .meta {
  margin-top: 4px;
  color: #5f88ab;
  font-size: 10px;
}

.version-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin: 14px 0 6px;
  color: var(--screen-text);
  font-size: 12px;
}

.tag {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 8px;
  border: 1px solid rgba(79, 195, 247, 0.3);
  color: #90caf9;
  font-size: 10px;
}

.tag.active {
  border-color: rgba(0, 230, 118, 0.4);
  color: var(--screen-safe);
}

.tag.archived {
  color: #6f97b8;
}

.mono {
  font-family: var(--screen-mono);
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

.hint {
  margin-top: 10px;
  color: #7fa7c9;
  font-size: 11px;
  line-height: 1.6;
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
}

.dialog-footer .right {
  display: flex;
  gap: 8px;
}

@media (max-width: 560px) {
  .status-grid {
    grid-template-columns: 1fr;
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
