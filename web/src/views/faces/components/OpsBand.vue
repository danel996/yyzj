<template>
  <section class="band">
    <div class="band-cell">
      <div class="band-title">
        <h4>最近任务</h4>
        <span class="band-note">最近 5 条</span>
      </div>
      <div class="jobs">
        <div v-for="row in rows" :key="row.id" class="job">
          <span class="kind">{{ row.kind }}</span>
          <span class="desc" :title="row.desc">{{ row.desc }}</span>
          <span class="st" :class="row.tone">{{ row.status }}</span>
          <span class="time mono">{{ row.time }}</span>
        </div>
        <div v-if="!rows.length" class="job-empty">暂无任务；初始化或训练后在这里显示最近 5 条。</div>
      </div>
    </div>

    <div class="band-cell right">
      <div class="band-title">
        <h4>系统自检</h4>
        <button type="button" class="link" @click="openLog">查看日志 →</button>
      </div>
      <div class="selfcheck">
        <div v-for="check in checks" :key="check.key" class="sc">
          <div class="n">{{ check.name }}</div>
          <div class="s">
            <i class="dot" :class="check.ok ? 'safe' : 'idle'"></i>{{ check.text }}
          </div>
          <div class="meta mono" :title="check.meta">{{ check.meta }}</div>
        </div>
        <div v-if="!checks.length" class="sc">
          <div class="n">系统自检</div>
          <div class="s"><i class="dot idle"></i>读取中…</div>
          <div class="meta">请稍候</div>
        </div>
      </div>
    </div>

    <el-dialog v-model="logVisible" title="系统日志" width="760px" append-to-body class="screen-dialog">
      <div class="log-tabs">
        <button
          type="button"
          class="log-tab"
          :class="{ on: logName === 'serve' }"
          @click="loadLog('serve')"
        >
          serve
        </button>
        <button
          type="button"
          class="log-tab"
          :class="{ on: logName === 'trainer' }"
          @click="loadLog('trainer')"
        >
          训练器
        </button>
        <span class="log-hint">最近 200 行</span>
      </div>
      <pre class="log mono">{{ logLoading ? '读取中…' : logText || '暂无日志' }}</pre>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import * as api from '@/api';
import type { FaceSummary, Job } from '@/api/types';
import type { CheckItem } from './types';

const props = defineProps<{
  jobs: Job[];
  checks: CheckItem[];
  faces: FaceSummary[];
}>();

const faceName = computed(() => {
  const map = new Map<string, string>();
  for (const face of props.faces) map.set(face.id, face.name || face.id);
  return map;
});

const rows = computed(() =>
  props.jobs.slice(0, 5).map((job) => ({
    id: job.id,
    kind: job.kind === 'bootstrap' ? '初始化' : '训练',
    desc: jobDescription(job),
    status: jobStatusText(job.status),
    tone: jobTone(job.status),
    time: timeText(job.finished_at || job.started_at || job.created_at)
  }))
);

function jobDescription(job: Job) {
  const name = faceName.value.get(job.face_id) || job.face_id;
  if (job.kind === 'bootstrap') return `${name} · 导入历史数据并训练初始模型`;
  const mode = job.mode === 'full' ? '全量训练' : '增量微调';
  return `${name} · ${mode}${job.algorithm ? ` ${job.algorithm}` : ''}`;
}

function jobStatusText(status: Job['status']) {
  const map: Record<string, string> = {
    queued: '排队中',
    running: '运行中',
    cancelling: '取消中',
    succeeded: '成功',
    failed: '失败',
    cancelled: '已取消',
    interrupted: '已中断'
  };
  return map[status] || status;
}

function jobTone(status: Job['status']) {
  if (status === 'succeeded') return 'ok';
  if (status === 'running' || status === 'queued' || status === 'cancelling') return 'run';
  if (status === 'failed' || status === 'interrupted') return 'bad';
  return 'dim';
}

function timeText(raw: string | null | undefined) {
  if (!raw) return '—';
  const match = raw.match(/(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : raw;
}

const logVisible = ref(false);
const logName = ref<'serve' | 'trainer'>('serve');
const logText = ref('');
const logLoading = ref(false);

function openLog() {
  logVisible.value = true;
  void loadLog('serve');
}

async function loadLog(name: 'serve' | 'trainer') {
  logName.value = name;
  logLoading.value = true;
  try {
    logText.value = (await api.fetchSystemLog(name)).text;
  } catch (error) {
    logText.value = error instanceof Error ? error.message : '日志读取失败';
  } finally {
    logLoading.value = false;
  }
}
</script>

<style scoped>
.band {
  display: grid;
  grid-template-columns: 1.55fr 1fr;
  margin-top: 20px;
  border: 1px solid var(--screen-border-soft);
  border-radius: 10px;
  background: rgba(9, 24, 40, 0.7);
  overflow: hidden;
}

.band-cell {
  padding: 14px 18px 15px;
  min-width: 0;
}

.band-cell.right {
  border-left: 1px solid var(--screen-border-soft);
}

.band-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}

.band-title h4 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: var(--screen-accent);
}

.link {
  border: none;
  background: transparent;
  color: #79a7c8;
  font-size: 10px;
  font-family: inherit;
  padding: 0;
  cursor: pointer;
}

.band-note {
  font-size: 10px;
  color: #6f97b8;
}

.link:hover,
.link:focus-visible {
  color: var(--screen-accent);
  text-decoration: underline;
  outline: none;
}

.jobs {
  display: flex;
  flex-direction: column;
}

.job {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px dashed rgba(30, 58, 90, 0.7);
  font-size: 11px;
}

.job:last-child {
  border-bottom: none;
}

.job .kind {
  width: 52px;
  color: #9fc3dd;
  flex: 0 0 auto;
}

.job .desc {
  flex: 1;
  min-width: 0;
  color: #d7e7f7;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job .time {
  width: 62px;
  text-align: right;
  font-size: 10px;
  color: #6f97b8;
  flex: 0 0 auto;
}

.job .st {
  font-size: 10px;
  padding: 2px 7px;
  border-radius: 8px;
  border: 1px solid currentColor;
  white-space: nowrap;
  flex: 0 0 auto;
}

.job .st.ok {
  color: var(--screen-safe);
}

.job .st.run {
  color: var(--screen-accent);
}

.job .st.bad {
  color: var(--screen-danger);
}

.job .st.dim {
  color: #7fa7c9;
}

.job-empty {
  padding: 14px 0 6px;
  text-align: center;
  font-size: 11px;
  color: #6f97b8;
}

.selfcheck {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}

.sc {
  padding: 8px 10px;
  border: 1px solid rgba(79, 195, 247, 0.14);
  border-radius: 8px;
  background: rgba(18, 45, 77, 0.4);
  min-width: 0;
}

.sc .n {
  font-size: 10px;
  color: #7fa7c9;
}

.sc .s {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 5px;
  font-size: 12px;
  color: #fff;
}

.sc .meta {
  margin-top: 4px;
  font-size: 9px;
  color: #5f88ab;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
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

.dot.idle {
  background: #5b7794;
}

.log-tabs {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.log-tab {
  border: 1px solid var(--screen-border-soft);
  border-radius: 6px;
  background: rgba(18, 45, 77, 0.55);
  color: var(--screen-dim);
  font-size: 11px;
  font-family: inherit;
  padding: 4px 12px;
  cursor: pointer;
}

.log-tab.on {
  border-color: var(--screen-accent);
  color: #fff;
  background: rgba(79, 195, 247, 0.18);
}

.log-hint {
  margin-left: auto;
  font-size: 10px;
  color: #6f97b8;
}

.log {
  max-height: 52vh;
  overflow: auto;
  margin: 0;
  padding: 12px;
  border-radius: 8px;
  background: #06111c;
  color: #cfe8ff;
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
}

.mono {
  font-family: var(--screen-mono);
}

@media (max-width: 1200px) {
  .band {
    grid-template-columns: 1fr;
  }

  .band-cell.right {
    border-left: none;
    border-top: 1px solid var(--screen-border-soft);
  }
}
</style>
