<template>
  <div class="header">
    <h1>{{ title }} · 矿压预测大屏</h1>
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
      <span class="srv-chip" title="数据来源：仿真 / 现场">数据源 <b>{{ sourceText }}</b></span>
      <span class="srv-chip" title="当前在线模型版本与最近 30 刀实测误差">
        模型 <b>{{ store.model?.version ?? '未加载' }}</b>
        <template v-if="maeText"> · 实测MAE <b>{{ maeText }}</b></template>
      </span>
      <el-button
        size="small"
        class="review-btn"
        :class="{ 'has-pending': store.pendingCount > 0, backlog: store.pendingBacklog }"
        :title="reviewTitle"
        @click="emit('open-review')"
      >
        待审 {{ store.pendingCount }}<template v-if="store.pendingBacklog"> · 积压</template>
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
 * 顶栏：工作面标题 + 实时连接开关 / 数据源 / 模型版本与实测 MAE / 待审入口 + 时钟。
 * 改造前的「系统正常 / N 个警告」是写死的假状态，已移除；告警状态以服务端推送为准。
 */
withDefaults(defineProps<{ title?: string }>(), { title: '40109 工作面' });
const emit = defineEmits<{ (event: 'open-review'): void }>();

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

const reviewTitle = computed(() =>
  store.pendingBacklog
    ? `待审 ${store.pendingCount} 刀，已超过积压阈值 ${store.pendingThreshold} 刀，训练将停在当前时间点`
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
  font-size: 20px;
  color: #fff;
  letter-spacing: 3px;
  text-shadow: 0 0 12px rgba(79, 195, 247, 0.5);
  margin: 0;
  white-space: nowrap;
}

.status-bar {
  display: flex;
  gap: 18px;
  align-items: center;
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
</style>
