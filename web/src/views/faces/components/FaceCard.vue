<template>
  <article
    class="face-card"
    :class="[`tone-${state.tone}`, `state-${state.key}`]"
    tabindex="0"
    :title="cardTitle"
    @click="runNext"
    @keydown.enter.self="runNext"
  >
    <div class="c-top">
      <div class="identity">
        <div class="c-name">{{ face.name || face.id }}</div>
        <div class="c-id">
          <span class="mono">{{ face.id }}</span>
          <span v-if="face.default" class="id-note">· 默认工作面</span>
          <span v-if="face.tag === 'mock'" class="id-note">· mock{{ demoStateText }}</span>
        </div>
      </div>
      <div class="c-top-right">
        <span v-if="backgroundTraining" class="mini-tag train">后台训练中</span>
        <span
          v-if="face.recognizer?.warning"
          class="mini-tag warn"
          :title="face.recognizer.warning"
        >识别精度未验证</span>
        <span class="pill" :class="state.tone">
          <i class="dot" :class="state.tone"></i>{{ state.label }}
        </span>
        <el-dropdown trigger="click" placement="bottom-end" @command="onCommand" @click.stop>
          <button type="button" class="kebab" title="更多操作" aria-label="更多操作" @click.stop>⋮</button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="training">训练模型</el-dropdown-item>
              <el-dropdown-item
                command="recognizer"
                :disabled="face.recognizer?.trainable === false"
                :title="face.recognizer?.trainable === false ? '该识别器无需识别模型训练' : ''"
              >
                识别模型
              </el-dropdown-item>
              <el-dropdown-item command="algo">算法参数</el-dropdown-item>
              <el-dropdown-item
                command="reconnect"
                :disabled="!face.loaded || !face.source_configured || face.maintenance_paused"
              >
                重连 OPC
              </el-dropdown-item>
              <el-dropdown-item
                v-if="face.tag === 'mock'"
                command="demo-reset"
                :disabled="!face.loaded || face.training?.state === 'running'"
              >
                重新演示
              </el-dropdown-item>
              <el-dropdown-item command="export">导出数据</el-dropdown-item>
              <el-dropdown-item command="anchor">刀号标定</el-dropdown-item>
              <el-dropdown-item command="delete">删除工作面</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <div class="setup" aria-label="工作面部署进度">
      <span
        v-for="step in setup.steps"
        :key="step.key"
        class="setup-step"
        :class="{ done: step.done, current: step.key === currentStep }"
      >
        <i class="step-dot"></i>{{ step.label }}
      </span>
    </div>

    <div class="metrics">
      <div class="metric">
        <b>{{ face.n_supports }}</b>
        <span>支架 / 台</span>
      </div>
      <div class="metric">
        <b>{{ stepText }}</b>
        <span>每刀推进 / m</span>
      </div>
      <div class="metric">
        <b>{{ face.history_cuts ?? '—' }}</b>
        <span>历史刀数</span>
      </div>
      <div class="metric">
        <b>{{ pendingText }}</b>
        <span>待处理刀</span>
      </div>
    </div>

    <div class="spark" :class="{ empty: !hasSpark }">
      <template v-if="hasSpark">
        <div class="cap">
          <span>近 20 刀峰值压力</span>
          <b class="mono">{{ lastPeakText }}</b>
        </div>
        <svg viewBox="0 0 100 34" preserveAspectRatio="none" role="img" aria-label="近 20 刀峰值压力曲线">
          <line x1="0" y1="11.3" x2="100" y2="11.3" class="grid" />
          <line x1="0" y1="22.6" x2="100" y2="22.6" class="grid" />
          <polygon v-if="sparkArea" :points="sparkArea" class="actual-area" />
          <line x1="0" :y1="thresholdY" x2="100" :y2="thresholdY" class="threshold" />
          <polyline v-if="sparkPredPath" :points="sparkPredPath" class="prediction" vector-effect="non-scaling-stroke" />
          <polyline :points="sparkPath" class="actual" vector-effect="non-scaling-stroke" />
          <circle v-if="singlePoint" :cx="singlePoint.x" :cy="singlePoint.y" r="1.4" class="actual-dot" vector-effect="non-scaling-stroke" />
        </svg>
        <div class="legend">
          <span><i class="line actual-line"></i>实测</span>
          <span v-if="sparkPredPath"><i class="line prediction-line"></i>预测</span>
          <span><i class="line threshold-line"></i>阈值 {{ warnMpa }} MPa</span>
          <span v-if="predictionMissing" class="legend-alert">预测未就绪</span>
        </div>
      </template>
      <div v-else class="spark-empty">
        <span>还没有历史数据</span>
        <small>初始化模型后生成压力预测曲线</small>
      </div>
    </div>

    <div class="opc">
      <i class="dot" :class="face.connected ? 'safe' : (face.running && !face.maintenance_paused ? 'warn' : 'idle')"></i>
      <span
        class="conn"
        :class="face.connected ? 'on' : (face.running && !face.maintenance_paused ? 'connecting' : 'off')"
      >
        {{ face.connected ? '已连接' : (face.maintenance_paused ? '检修暂停' : face.running ? '连接中' : '未连接') }}
      </span>
      <span class="addr mono" :title="face.url || ''">{{ face.url || '未配置 OPC 地址' }}</span>
      <button
        v-if="face.url"
        type="button"
        class="copy"
        title="复制 OPC 地址"
        @click.stop="copyAddress"
      >
        复制
      </button>
    </div>

    <div class="context">
      <span>最近采集 <b class="mono">{{ lastReadText }}</b></span>
      <span v-if="offsetText">· 时钟偏差 <b class="mono">{{ offsetText }}</b></span>
    </div>

    <div v-if="face.last_error" class="card-error" :title="face.last_error">{{ face.last_error }}</div>

    <div v-if="trainingWarning" class="todo" :title="trainingWarning">
      <span>{{ trainingWarning }}</span>
    </div>

    <div v-if="setup.next !== 'none'" class="c-foot">
      <button
        type="button"
        class="btn primary"
        :title="primaryText"
        @click.stop="runNext"
      >
        {{ primaryText }}
      </button>
    </div>
  </article>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import type { FaceSummary } from '@/api/types';
import {
  FACE_NEXT_LABELS,
  resolveFaceSetup,
  resolveFaceState,
  trainingActionLabel,
  type FaceNextAction
} from '@/utils/faceState';

const props = withDefaults(
  defineProps<{
    face: FaceSummary;
    warnMpa?: number;
    pressureMax?: number;
  }>(),
  { warnMpa: 35, pressureMax: 60 }
);

const emit = defineEmits<{
  (event: 'action', face: FaceSummary, action: FaceNextAction): void;
  (event: 'reconnect', face: FaceSummary): void;
  (event: 'recognizer', face: FaceSummary): void;
  (event: 'algo', face: FaceSummary): void;
  (event: 'demo-reset', face: FaceSummary): void;
  (event: 'export', face: FaceSummary): void;
  (event: 'anchor', face: FaceSummary): void;
  (event: 'delete', face: FaceSummary): void;
}>();

const state = computed(() => resolveFaceState(props.face));
const setup = computed(() => resolveFaceSetup(props.face));
const demoStateText = computed(() => {
  const state = props.face.demo?.mock_state;
  const labels: Record<string, string> = {
    waiting: '等待开始',
    running: '回放中',
    finished: '已放完',
    out_of_range: '起始刀超出范围'
  };
  return state ? ` · ${labels[state] || state}` : '';
});
const training = computed(() => props.face.training);
const backgroundTraining = computed(
  () =>
    training.value?.state === 'running' &&
    training.value.total > 0 &&
    training.value.ready >= training.value.total
);
const currentStep = computed(() => setup.value.steps.find((step) => !step.done)?.key || '');
const nextLabel = computed(() =>
  setup.value.next === 'none' ? '' : FACE_NEXT_LABELS[setup.value.next]
);
const cardTitle = computed(() => {
  if (setup.value.next === 'none') return '部署完成';
  if (training.value?.state === 'running') return '点击查看训练进度';
  return `点击${nextLabel.value}`;
});
const primaryText = computed(() => {
  const t = training.value;
  if (t?.state === 'running' && t.ready < t.total) return `训练中 ${t.ready}/${t.total} · 查看 →`;
  if (t?.retryable) {
    return `${trainingActionLabel(t.state)} →`;
  }
  if (setup.value.next === 'restart') return '重启 serve 加载';
  return `${nextLabel.value} →`;
});
const trainingWarning = computed(() => {
  const t = training.value;
  if (!t?.retryable) return '';
  if (!props.face.loaded || props.face.restart_required) return '';
  switch (t.state) {
    case 'not_started':
      return '历史已保存，训练尚未开始；请点击“开始训练”';
    case 'failed':
      return t.message ? `训练未完成：${t.message}` : '训练失败或已中断；请点击“重新训练”';
    case 'cancelled':
      return '训练已取消；请点击“重新训练”';
    case 'partial':
      return `已就绪 ${t.ready}/${t.total}；请点击“重试未就绪算法”`;
    default:
      return '';
  }
});
const stepText = computed(() => {
  const value = Number(props.face.step_m);
  return Number.isFinite(value) ? value.toFixed(3) : '—';
});
const pendingText = computed(() =>
  typeof props.face.pending_count === 'number' ? props.face.pending_count : '—'
);
const predictionMissing = computed(() => {
  const ready = props.face.prediction_ready || {};
  return props.face.model_ready && Object.values(ready).some((value) => !value);
});

const sparkValues = computed(() =>
  (props.face.spark || []).filter((value) => Number.isFinite(value))
);
const hasSpark = computed(() => sparkValues.value.length >= 1);
const lastPeakText = computed(() => {
  const values = sparkValues.value;
  return values.length ? `${values[values.length - 1].toFixed(1)} MPa` : '—';
});

const sparkPath = computed(() => {
  const values = sparkValues.value;
  if (values.length < 2) return '';
  const height = 34;
  const pad = 2;
  const span = height - pad * 2;
  const max = props.pressureMax || 60;
  const step = 100 / (values.length - 1);
  return values
    .map((value, index) => {
      const clamped = Math.min(Math.max(value, 0), max);
      const x = index * step;
      const y = height - pad - (clamped / max) * span;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(' ');
});

const sparkArea = computed(() => (sparkPath.value ? `${sparkPath.value} 100,34 0,34` : ''));

const singlePoint = computed(() => {
  const values = sparkValues.value;
  if (values.length !== 1) return null;
  const height = 34;
  const pad = 2;
  const max = props.pressureMax || 60;
  const clamped = Math.min(Math.max(values[0], 0), max);
  return { x: 50, y: height - pad - (clamped / max) * (height - pad * 2) };
});

const sparkPredValues = computed(() => props.face.spark_pred || []);
const sparkPredPath = computed(() => {
  const values = sparkPredValues.value;
  if (values.length < 2) return '';
  const height = 34;
  const pad = 2;
  const span = height - pad * 2;
  const max = props.pressureMax || 60;
  const step = 100 / (values.length - 1);
  const points: string[] = [];
  values.forEach((value, index) => {
    if (typeof value !== 'number' || !Number.isFinite(value)) return;
    const clamped = Math.min(Math.max(value, 0), max);
    const y = height - pad - (clamped / max) * span;
    points.push(`${(index * step).toFixed(2)},${y.toFixed(2)}`);
  });
  return points.length >= 2 ? points.join(' ') : '';
});

const thresholdY = computed(() => {
  const height = 34;
  const pad = 2;
  const max = props.pressureMax || 60;
  return height - pad - (Math.min(Math.max(props.warnMpa, 0), max) / max) * (height - pad * 2);
});

const lastReadText = computed(() => {
  const raw = props.face.last_read_at;
  if (!raw) return '—';
  const match = raw.match(/(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : raw;
});

const offsetText = computed(() => {
  const value = props.face.clock_offset_seconds;
  if (typeof value !== 'number' || !Number.isFinite(value)) return '';
  return `${Math.abs(value) < 1 ? value.toFixed(2) : value.toFixed(1)} s`;
});

function onCommand(command: string) {
  if (command === 'training') emit('action', props.face, 'train');
  else if (command === 'recognizer') emit('recognizer', props.face);
  else if (command === 'algo') emit('algo', props.face);
  else if (command === 'reconnect') emit('reconnect', props.face);
  else if (command === 'demo-reset') emit('demo-reset', props.face);
  else if (command === 'export') emit('export', props.face);
  else if (command === 'anchor') emit('anchor', props.face);
  else if (command === 'delete') emit('delete', props.face);
}

function runNext() {
  if (setup.value.next === 'none') return;
  emit('action', props.face, setup.value.next);
}

async function copyAddress() {
  const url = props.face.url;
  if (!url) return;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(url);
    } else {
      const textarea = document.createElement('textarea');
      textarea.value = url;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
    }
    ElMessage.success('已复制 OPC 地址');
  } catch {
    ElMessage.error('复制失败，请手动选择地址');
  }
}
</script>

<style scoped>
.face-card {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 16px 17px 15px;
  border: 1px solid rgba(79, 195, 247, 0.26);
  border-radius: 10px;
  background: linear-gradient(165deg, rgba(14, 45, 78, 0.92), rgba(7, 18, 30, 0.95));
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.3);
  color: var(--screen-text);
  cursor: pointer;
  transition: border-color 0.18s, transform 0.18s, box-shadow 0.18s;
  min-height: 390px;
}

.face-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 14%;
  right: 14%;
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--screen-accent), transparent);
  opacity: 0.55;
  pointer-events: none;
}

.face-card.tone-warn::before {
  background: linear-gradient(90deg, transparent, var(--screen-warn), transparent);
}

.face-card.tone-danger::before {
  background: linear-gradient(90deg, transparent, var(--screen-danger), transparent);
}

.face-card:hover,
.face-card:focus-visible {
  border-color: var(--screen-accent);
  transform: translateY(-2px);
  box-shadow: 0 14px 34px rgba(0, 0, 0, 0.45), 0 0 0 1px rgba(79, 195, 247, 0.18);
  outline: none;
}

.face-card:focus-visible {
  box-shadow: 0 0 0 2px var(--screen-accent), 0 14px 34px rgba(0, 0, 0, 0.45);
}

.c-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.identity {
  min-width: 0;
}

.c-name {
  font-size: 17px;
  font-weight: 700;
  color: #fff;
  letter-spacing: 0.3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.c-id {
  margin-top: 4px;
  font-size: 11px;
  color: #6f9bc0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.id-note {
  color: #7fa7c9;
}

.c-top-right {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 0 0 auto;
}

.mini-tag {
  font-size: 9px;
  padding: 2px 7px;
  border-radius: 8px;
  border: 1px solid rgba(255, 145, 0, 0.45);
  color: #ffcc80;
  background: rgba(255, 145, 0, 0.1);
  white-space: nowrap;
}

.mini-tag.train {
  border-color: rgba(79, 195, 247, 0.45);
  color: #90caf9;
  background: rgba(79, 195, 247, 0.12);
}

.mini-tag.warn {
  border-color: rgba(255, 145, 0, 0.45);
  color: #ffcc80;
  background: rgba(255, 145, 0, 0.12);
}

.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  padding: 4px 10px;
  border-radius: 10px;
  border: 1px solid currentColor;
  line-height: 1.2;
  white-space: nowrap;
}

.pill.safe {
  color: var(--screen-safe);
  background: rgba(0, 230, 118, 0.1);
}

.pill.warn {
  color: var(--screen-warn);
  background: rgba(255, 145, 0, 0.12);
}

.pill.danger {
  color: var(--screen-danger);
  background: rgba(255, 23, 68, 0.12);
}

.pill.idle {
  color: #a9cce4;
  background: rgba(144, 202, 249, 0.08);
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
  background: #5b7794;
}

.dot.safe {
  background: var(--screen-safe);
  box-shadow: 0 0 6px var(--screen-safe);
}

.dot.warn {
  background: var(--screen-warn);
  box-shadow: 0 0 6px var(--screen-warn);
}

.dot.danger {
  background: var(--screen-danger);
  box-shadow: 0 0 6px var(--screen-danger);
  animation: blink 1.5s infinite;
}

.dot.idle {
  background: #5b7794;
}

@keyframes blink {
  0%,
  100% {
    opacity: 1;
  }

  50% {
    opacity: 0.35;
  }
}

.kebab {
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid rgba(79, 195, 247, 0.2);
  border-radius: 6px;
  background: rgba(79, 195, 247, 0.06);
  color: #7fa7c9;
  font-size: 15px;
  line-height: 1;
  font-family: inherit;
  cursor: pointer;
  padding: 0;
}

.kebab:hover,
.kebab:focus-visible {
  color: #fff;
  border-color: var(--screen-accent);
  outline: none;
  box-shadow: 0 0 0 2px rgba(79, 195, 247, 0.45);
}

.meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 11px;
  min-height: 20px;
}

.algo {
  font-size: 10px;
  padding: 3px 8px;
  border-radius: 8px;
  border: 1px solid rgba(225, 190, 231, 0.35);
  color: #e1bee7;
  background: rgba(225, 190, 231, 0.1);
  font-family: var(--screen-mono);
}

.algo.muted {
  border-color: rgba(79, 195, 247, 0.18);
  color: #6f97b8;
  background: rgba(79, 195, 247, 0.04);
}

.setup {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.setup-step {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid rgba(79, 195, 247, 0.14);
  border-radius: 10px;
  background: rgba(8, 22, 38, 0.5);
  color: #5f88ab;
  font-size: 10px;
  white-space: nowrap;
}

.step-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #3a5a78;
  flex: 0 0 auto;
}

.setup-step.done {
  color: var(--screen-safe);
  border-color: rgba(0, 230, 118, 0.3);
}

.setup-step.done .step-dot {
  background: var(--screen-safe);
  box-shadow: 0 0 5px var(--screen-safe);
}

.setup-step.current {
  color: #fff;
  border-color: var(--screen-accent);
  background: rgba(79, 195, 247, 0.14);
}

.setup-step.current .step-dot {
  background: var(--screen-accent);
  box-shadow: 0 0 6px var(--screen-accent);
}

.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  margin: 12px 0 10px;
  border: 1px solid rgba(79, 195, 247, 0.16);
  border-radius: 8px;
  overflow: hidden;
  background: rgba(79, 195, 247, 0.16);
}

.metric {
  padding: 9px 6px 8px;
  text-align: center;
  background: rgba(9, 26, 44, 0.92);
  min-width: 0;
}

.metric b {
  display: block;
  font-size: 18px;
  font-family: var(--screen-mono);
  color: #fff;
  line-height: 1.1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.metric span {
  display: block;
  margin-top: 4px;
  font-size: 10px;
  color: #7fa7c9;
  letter-spacing: 0.3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.c-top,
.meta-row,
.metrics,
.opc,
.context,
.card-error,
.todo,
.c-foot {
  flex-shrink: 0;
}

.spark {
  border: 1px solid rgba(79, 195, 247, 0.14);
  border-radius: 8px;
  background: rgba(8, 22, 38, 0.8);
  padding: 8px 10px 6px;
  min-height: 108px;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
}

.spark.empty {
  justify-content: center;
}

.cap {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 10px;
  color: #7fa7c9;
  margin-bottom: 2px;
}

.cap b {
  font-family: var(--screen-mono);
  color: #cfe8ff;
  font-weight: 400;
}

.spark svg {
  display: block;
  width: 100%;
  height: 0;
  flex: 1 1 0;
  min-height: 0;
}

.grid {
  stroke: rgba(79, 195, 247, 0.1);
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}

.threshold {
  stroke: rgba(79, 195, 247, 0.45);
  stroke-width: 1;
  stroke-dasharray: 4 3;
  vector-effect: non-scaling-stroke;
}

.actual {
  fill: none;
  stroke: var(--screen-safe);
  stroke-width: 1.6;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.actual-area {
  fill: rgba(0, 230, 118, 0.08);
  stroke: none;
}

.actual-dot {
  fill: var(--screen-safe);
  stroke: none;
}

.prediction {
  fill: none;
  stroke: #e1bee7;
  stroke-width: 1.4;
  stroke-dasharray: 4 3;
  opacity: 0.8;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-top: 4px;
  font-size: 9px;
  color: #6f97b8;
}

.legend i.line {
  display: inline-block;
  width: 8px;
  height: 2px;
  vertical-align: middle;
  margin-right: 4px;
}

.actual-line {
  background: var(--screen-safe);
}

.threshold-line {
  background: rgba(79, 195, 247, 0.55);
}

.prediction-line {
  background: #e1bee7;
}

.legend-alert {
  color: var(--screen-warn);
}

.spark-empty {
  text-align: center;
  color: #6f97b8;
  font-size: 11px;
  line-height: 1.7;
}

.spark-empty small {
  display: block;
  font-size: 10px;
  color: #54758f;
}

.opc {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 10px;
  padding: 6px 10px;
  border-radius: 6px;
  border: 1px solid rgba(79, 195, 247, 0.12);
  background: rgba(79, 195, 247, 0.06);
  font-size: 11px;
  color: #8fc7ee;
}

.opc .conn {
  flex: 0 0 auto;
  color: #7fa7c9;
  font-size: 10px;
  white-space: nowrap;
}

.opc .conn.on {
  color: var(--screen-safe);
}

.opc .conn.connecting {
  color: var(--screen-warn);
}

.opc .addr {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.copy {
  border: none;
  background: transparent;
  color: #6f9bc0;
  font-size: 10px;
  font-family: inherit;
  padding: 0;
  cursor: pointer;
  white-space: nowrap;
}

.copy:hover,
.copy:focus-visible {
  color: var(--screen-accent);
  outline: none;
}

.context {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 8px;
  font-size: 10px;
  color: #7fa7c9;
}

.context b {
  color: #cfe8ff;
  font-weight: 400;
}

.card-error {
  margin-top: 8px;
  font-size: 10px;
  line-height: 1.5;
  color: #ff9aa2;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.todo {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  border-left: 2px solid var(--screen-warn);
  background: rgba(255, 145, 0, 0.1);
  color: #ffcc80;
  font-size: 11px;
}

.todo.danger {
  border-left-color: var(--screen-danger);
  background: rgba(255, 23, 68, 0.1);
  color: #ff9aa2;
}

.todo span {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.todo-btn {
  border: none;
  background: transparent;
  color: var(--screen-accent);
  font-size: 11px;
  font-weight: 600;
  font-family: inherit;
  padding: 0;
  cursor: pointer;
  white-space: nowrap;
}

.todo-btn:hover,
.todo-btn:focus-visible {
  text-decoration: underline;
  outline: none;
}

.c-foot {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-top: auto;
  padding-top: 12px;
}

.btn {
  font-family: inherit;
  font-size: 12px;
  border-radius: 8px;
  padding: 8px 15px;
  border: 1px solid rgba(79, 195, 247, 0.42);
  background: rgba(79, 195, 247, 0.1);
  color: var(--screen-accent);
  white-space: nowrap;
  cursor: pointer;
}

.btn:hover,
.btn:focus-visible {
  background: rgba(79, 195, 247, 0.2);
  outline: none;
  box-shadow: 0 0 0 2px rgba(79, 195, 247, 0.35);
}

.btn.primary {
  flex: 1.4;
  background: linear-gradient(180deg, #2fa8e0, #1878ad);
  border-color: var(--screen-accent);
  color: #fff;
  font-weight: 600;
  box-shadow: 0 0 14px rgba(79, 195, 247, 0.3), inset 0 1px 0 rgba(255, 255, 255, 0.22);
}

.btn.primary.dim {
  opacity: 0.45;
  box-shadow: none;
}

.btn.ghost {
  flex: 1;
  background: transparent;
  border-color: var(--screen-border-soft);
  color: var(--screen-dim);
}

.btn.ghost:hover,
.btn.ghost:focus-visible {
  color: #fff;
  border-color: var(--screen-accent);
}

.mono {
  font-family: var(--screen-mono);
}

@media (max-width: 1100px) {
  .face-card {
    min-height: 0;
  }

  .c-name {
    font-size: 15px;
  }

  .meta-row,
  .spark {
    display: none;
  }

  .metrics {
    margin: 10px 0;
  }
}
</style>
