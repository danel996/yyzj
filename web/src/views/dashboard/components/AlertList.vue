<template>
  <ModulePanel title="预警信息" sub="服务端推送">
    <div class="alert-panel">
      <div v-if="!items.length" class="alert-empty">暂无告警</div>
      <div v-for="(item, index) in items" :key="`${item.time}-${index}`" class="alert-item" :class="LEVEL_CLASS[item.level]">
        <span class="alert-time">{{ item.time }}</span>{{ item.msg }}
      </div>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import ModulePanel from '@/components/ModulePanel.vue';
import { LEVEL_CLASS } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';

/**
 * 预警信息：只显示服务端推送的告警（连接快照里的最近 20 条 + 后续实时消息）。
 * 改造前这里会拼接一组前端写死的演示告警，已移除——大屏不展示无数据源的内容。
 */
const store = useScreenStore();

const items = computed(() => store.alerts.slice(0, 20));
</script>

<style scoped>
.alert-empty {
  padding: 12px 0;
  text-align: center;
  font-size: 11px;
  color: var(--screen-dim);
}
</style>
