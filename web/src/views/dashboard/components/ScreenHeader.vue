<template>
  <div class="header">
    <h1>
      <span class="system-title">液压支架立柱压力智能监测与预测系统</span>
    </h1>
    <div class="status-bar">
      <el-select
        v-if="store.faces.length > 1"
        class="face-select"
        size="small"
        :model-value="store.faceId"
        placeholder="工作面"
        @change="onFaceChange"
      >
        <el-option v-for="face in store.faces" :key="face.id" :label="face.name" :value="face.id" />
      </el-select>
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
      <el-button
        size="small"
        class="settings-btn"
        title="模型管理与阈值设置"
        @click="emit('open-settings')"
      >
        设置
      </el-button>
      <span class="time-display">{{ clock.text }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useScreenStore } from '@/store/modules/screen';
import { useClock } from '@/composables/useClock';

/**
 * 顶栏：系统标题 + 工作面选择器 / 实时连接开关 / 待处理 / 历史数据 / 设置入口 + 时钟。
 * 工作面 id/支架数不进标题，只在选择器中显示工作面的 name。
 */
const emit = defineEmits<{
  (event: 'open-review'): void;
  (event: 'open-history'): void;
  (event: 'open-settings'): void;
}>();

const store = useScreenStore();
const clock = useClock();

function onFaceChange(id: string) {
  store.setFace(id);
}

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
  width: 150px;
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
