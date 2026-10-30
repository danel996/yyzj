<template>
  <div class="header">
    <h1>
      <span class="system-title">液压支架立柱压力智能监测与预测系统</span>
      <span v-if="title" class="face-title">{{ title }}</span>
    </h1>
    <div class="status-bar">
      <button
        type="button"
        class="srv-chip conn-btn"
        :class="{ off: !store.connected }"
        :aria-pressed="store.connected"
        :title="connectionTitle"
        @click="toggleConnection"
      >
        {{ connectionText }}
      </button>
      <span class="srv-chip source-chip" title="数据来源：仿真 / 现场">数据源 <b>{{ sourceText }}</b></span>
      <span class="srv-chip" title="当前在线模型版本与最近 30 刀实测误差">
        模型 <b>{{ modelText }}</b>
        <template v-if="maeText"> · 实测MAE <b>{{ maeText }}</b></template>
      </span>
      <span
        v-if="staleness"
        class="srv-chip stale-chip"
        :class="staleness.className"
        :title="staleness.title"
      >
        模型陈旧度 <b>{{ staleness.text }}</b>
      </span>
      <el-button
        size="small"
        class="settings-btn"
        title="模型管理与阈值设置"
        @click="emit('open-settings')"
      >
        设置
      </el-button>
      <el-button
        size="small"
        class="history-btn"
        title="查看每一刀、每个支架的历史数据"
        @click="emit('open-history')"
      >
        历史数据
      </el-button>
      <el-button
        size="small"
        class="review-btn"
        :class="{ 'has-pending': store.pendingCount > 0, backlog: store.pendingBacklog }"
        :title="reviewTitle"
        @click="emit('open-review')"
      >
        待处理 {{ store.pendingCount }}<template v-if="store.pendingBacklog"> · 积压</template>
      </el-button>
      <span class="time-display">{{ clock.text }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useScreenStore } from '@/store/modules/screen';
import { useClock } from '@/composables/useClock';
import { fmt } from '@/utils/format';

/**
 * 顶栏：工作面标题 + 实时连接开关 / 数据源 / 模型版本与实测 MAE / 待处理入口 + 时钟。
 * 改造前的「系统正常 / N 个警告」是写死的假状态，已移除；告警状态以服务端推送为准。
 */
withDefaults(defineProps<{ title?: string }>(), { title: '40109 工作面' });
const emit = defineEmits<{
  (event: 'open-review'): void;
  (event: 'open-history'): void;
  (event: 'open-settings'): void;
}>();

const store = useScreenStore();
const clock = useClock();

const connectionText = computed(() => {
  if (store.connected) return '实时连接';
  return store.connectionPaused ? '连接已断开' : '连接断开，重连中';
});

const connectionTitle = computed(() => {
  if (store.connected) return '实时连接已开启，点击断开';
  if (store.connectionPaused) return '实时连接已关闭，点击恢复';
  return '正在自动重连，点击停止';
});

/** 实时连接开关：开启时点击断开，关闭（或正在重连）时点击连接/停止重连 */
function toggleConnection() {
  if (store.connected || !store.connectionPaused) store.disconnect();
  else store.connect();
}

const sourceText = computed(() => {
  const source = store.source;
  if (source === 'sim') return '仿真';
  if (source === 'remote') return '现场';
  if (source === 'real') return '历史';
  return source || '-';
});

const maeText = computed(() => {
  const mae = store.liveMae?.mae;
  return mae === null || mae === undefined ? '' : `${fmt(mae)} / 基线 ${fmt(store.liveMae?.baseline_mae)}`;
});

/** 模型版本：算法名 + 各自版本（rf_lstm v0008 · pb_hgb v0011） */
const modelText = computed(() => {
  const entries = Object.entries(store.algorithms || {});
  if (entries.length) {
    return entries.map(([name, status]) => `${name} ${status?.version ?? '未加载'}`).join(' · ');
  }
  return store.model?.version ?? '未加载';
});

function formatAge(hours: number): string {
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} 分钟`;
  if (hours < 48) return `${hours.toFixed(1)} 小时`;
  return `${(hours / 24).toFixed(1)} 天`;
}

function describeStaleness(age: number | null, behind: number | null) {
  const level =
    (age !== null && age > 168) || (behind !== null && behind > 150)
      ? 2
      : (age !== null && age > 48) || (behind !== null && behind > 60)
        ? 1
        : 0;
  const ageText = age === null ? '训练时间未知' : `训练 ${formatAge(age)}前`;
  const behindText = behind === null ? '落后刀数未知' : `落后 ${behind} 刀`;
  return {
    level,
    short: `${ageText} · ${behindText}`,
    title:
      `距上次训练：${age === null ? '未知' : formatAge(age)}；落后最新刀：${behind ?? '未知'} 刀。` +
      '超过 48 小时或 60 刀显示黄色，超过 7 天或 150 刀显示红色。'
  };
}

/** 模型陈旧度：训练静默停摆时，版本号和预测曲线都可能看起来正常，必须有独立指示。
 *  双算法时取最陈旧的一条作为顶栏提示，悬停可看各自明细。 */
const staleness = computed(() => {
  const entries = Object.entries(store.algorithms || {}).filter(([, status]) => status?.version);
  if (!entries.length) {
    const m = store.model;
    if (!m) return null;
    const d = describeStaleness(m.age_hours ?? null, m.behind_cuts ?? null);
    return { text: d.short, level: d.level, className: d.level === 2 ? 'danger' : d.level === 1 ? 'warn' : '', title: d.title };
  }
  const items = entries.map(([name, status]) => ({
    name,
    ...describeStaleness(status.age_hours ?? null, status.behind_cuts ?? null)
  }));
  const worst = items.reduce((a, b) => (b.level > a.level ? b : a), items[0]);
  return {
    text: worst.short,
    level: worst.level,
    className: worst.level === 2 ? 'danger' : worst.level === 1 ? 'warn' : '',
    title: items.map((item) => `${item.name}：${item.title}`).join('\n')
  };
});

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

.header h1 .face-title {
  flex-shrink: 0;
  font-size: 12px;
  letter-spacing: 1px;
  color: #90caf9;
  text-shadow: none;
}


.status-bar {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-shrink: 1;
  min-width: 0;
}

/* 实时连接开关：沿用 srv-chip 外观，点击切换 WebSocket 连接 */
.conn-btn {
  font-family: inherit;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background 0.2s, border-color 0.2s, color 0.2s;
}

.conn-btn::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--screen-safe);
  box-shadow: 0 0 6px var(--screen-safe);
  flex-shrink: 0;
}

.conn-btn.off::before {
  background: var(--screen-warn);
  box-shadow: 0 0 6px var(--screen-warn);
}

.conn-btn:hover,
.conn-btn:focus-visible {
  background: rgba(79, 195, 247, 0.25);
  border-color: var(--screen-accent);
  outline: none;
}

.conn-btn.off:hover,
.conn-btn.off:focus-visible {
  background: rgba(255, 145, 0, 0.2);
  border-color: var(--screen-warn);
}

/* 模型陈旧度：黄色提醒，红色表示训练很可能已静默停摆 */
.stale-chip.warn {
  color: var(--screen-warn);
  border-color: var(--screen-warn);
  background: rgba(255, 145, 0, 0.12);
}

.stale-chip.danger {
  color: var(--screen-danger);
  border-color: var(--screen-danger);
  background: rgba(255, 23, 68, 0.15);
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

/* 窄屏（浏览器窗口较小时）隐藏次要状态，保证标题和主要操作完整可见 */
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

  .source-chip,
  .stale-chip {
    display: none;
  }
}
</style>
