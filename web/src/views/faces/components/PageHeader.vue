<template>
  <header class="page-header">
    <div class="brand">
      <span class="sys">液压支架立柱压力智能监测与预测系统</span>
      <span class="sep"></span>
      <span class="page-name">工作面总览</span>
    </div>

    <div class="actions">
      <span class="chip" :class="{ bad: !serveOk }" :title="serveOk ? 'serve 健康检查正常' : 'serve 健康检查失败'">
        <i class="dot" :class="serveOk ? 'safe' : 'warn'"></i>
        {{ serveOk ? 'serve 运行中' : '服务未响应' }}
      </span>
      <span class="sys-divider" aria-hidden="true"></span>
      <button
        type="button"
        class="btn restart-btn"
        :class="{ spinning: restarting }"
        :disabled="restarting"
        title="重启 serve（所有工作面）"
        aria-label="重启 serve"
        @click="emit('restart')"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4.5h-4.5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <span class="restart-label">重启 serve</span>
      </button>
      <el-tooltip v-if="showEnter" :disabled="canEnter || !entryHint" :content="entryHint" placement="bottom-end">
        <span class="enter-wrap">
          <button type="button" class="btn primary" :disabled="!canEnter" @click="enterDefault">
            进入大屏 →
          </button>
          <el-dropdown
            v-if="readyFaces.length > 1"
            trigger="click"
            placement="bottom-end"
            @command="onPick"
          >
            <button type="button" class="enter-caret" :disabled="!canEnter" aria-label="选择工作面">
              ▾
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="face in readyFaces" :key="face.id" :command="face.id">
                  {{ face.name || face.id }}<span class="opt-id"> · {{ face.id }}</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </span>
      </el-tooltip>
      <button type="button" class="btn" @click="emit('settings')">设置</button>
    </div>
  </header>
</template>

<script setup lang="ts">
import type { FaceSummary } from '@/api/types';

const props = withDefaults(
  defineProps<{
    serveOk?: boolean;
    restarting?: boolean;
    showEnter?: boolean;
    canEnter?: boolean;
    entryHint?: string;
    readyFaces?: FaceSummary[];
    entryFaceId?: string;
  }>(),
  { canEnter: false, entryHint: '', readyFaces: () => [], entryFaceId: '', showEnter: true }
);

const emit = defineEmits<{
  (event: 'restart'): void;
  (event: 'settings'): void;
  (event: 'enter', id: string): void;
}>();

function enterDefault() {
  if (!props.canEnter) return;
  const id = props.entryFaceId || props.readyFaces[0]?.id;
  if (id) emit('enter', id);
}

function onPick(id: string) {
  if (id) emit('enter', id);
}
</script>

<style scoped>
.page-header {
  height: 56px;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 28px;
  background: linear-gradient(90deg, #070f1a 0%, #0c2848 40%, #0c2848 60%, #070f1a 100%);
  border-bottom: 1px solid var(--screen-border);
  position: relative;
  z-index: 3;
}

.page-header::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 8%;
  right: 8%;
  height: 1px;
  background: linear-gradient(90deg, transparent, var(--screen-accent), transparent);
  box-shadow: 0 0 8px var(--screen-accent);
  pointer-events: none;
}

.brand {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.sys {
  font-size: 15px;
  letter-spacing: 0.5px;
  color: #fff;
  text-shadow: 0 0 12px rgba(79, 195, 247, 0.5);
  white-space: nowrap;
}

.sep {
  width: 1px;
  height: 16px;
  background: rgba(79, 195, 247, 0.35);
  flex: 0 0 auto;
}

.page-name {
  font-size: 14px;
  color: var(--screen-dim);
  letter-spacing: 1px;
  white-space: nowrap;
}

.actions {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-shrink: 0;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--screen-dim);
  padding: 5px 11px;
  border: 1px solid var(--screen-border-soft);
  border-radius: 12px;
  background: rgba(18, 45, 77, 0.55);
  white-space: nowrap;
}

.chip.bad {
  color: var(--screen-warn);
  border-color: rgba(255, 145, 0, 0.55);
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
}

.dot.safe {
  background: var(--screen-safe);
  box-shadow: 0 0 6px var(--screen-safe);
}

.dot.warn {
  background: var(--screen-warn);
  box-shadow: 0 0 6px var(--screen-warn);
}

.sys-divider {
  width: 1px;
  height: 18px;
  background: var(--screen-border-soft);
  flex: 0 0 auto;
}

.restart-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
}

.restart-btn svg {
  width: 14px;
  height: 14px;
  flex: 0 0 auto;
}

.restart-btn.spinning svg {
  animation: rotate 0.9s linear infinite;
}

@keyframes rotate {
  to {
    transform: rotate(360deg);
  }
}

.btn {
  font-family: inherit;
  font-size: 12px;
  border-radius: 8px;
  padding: 8px 16px;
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
  border-color: var(--screen-accent);
  background: linear-gradient(180deg, #2fa8e0, #1878ad);
  color: #fff;
  font-weight: 600;
  box-shadow: 0 0 14px rgba(79, 195, 247, 0.3), inset 0 1px 0 rgba(255, 255, 255, 0.22);
}

.btn.primary:hover,
.btn.primary:focus-visible {
  background: linear-gradient(180deg, #45b6e8, #1e86bd);
}

.btn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
  box-shadow: none;
}

.enter-wrap {
  display: inline-flex;
  align-items: stretch;
}

.enter-wrap .btn.primary {
  border-top-right-radius: 0;
  border-bottom-right-radius: 0;
}

.enter-caret {
  font-family: inherit;
  font-size: 11px;
  line-height: 1;
  padding: 0 8px;
  border: 1px solid var(--screen-accent);
  border-left: none;
  border-top-right-radius: 8px;
  border-bottom-right-radius: 8px;
  background: linear-gradient(180deg, #2fa8e0, #1878ad);
  color: #fff;
  cursor: pointer;
}

.enter-caret:hover,
.enter-caret:focus-visible {
  background: linear-gradient(180deg, #45b6e8, #1e86bd);
  outline: none;
}

.enter-caret:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.opt-id {
  color: var(--screen-dim);
  font-size: 11px;
}

@media (max-width: 1280px) {
  .page-header {
    padding: 0 18px;
  }

  .sys {
    font-size: 14px;
  }

  .actions {
    gap: 6px;
  }
}

@media (max-width: 1100px) {
  .restart-btn {
    padding: 8px 10px;
  }

  .restart-label {
    display: none;
  }
}
</style>
