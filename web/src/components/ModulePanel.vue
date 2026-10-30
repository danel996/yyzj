<template>
  <div class="module-panel" :style="panelStyle">
    <div class="module-title">
      <span class="module-name"><slot name="title">{{ title }}</slot></span>
      <div class="module-controls">
        <span v-if="sub" class="sub">{{ sub }}</span>
        <slot name="actions" />
      </div>
    </div>
    <div v-if="$slots.stats" class="module-stats">
      <slot name="stats" />
    </div>
    <slot />
  </div>
</template>

<script setup lang="ts">
/** 大屏通用模块面板：标题栏（标题 + 副标题 + 右侧操作区）+ 统计块 + 内容区 */
const props = defineProps<{
  title?: string;
  sub?: string;
  /** 同列内的伸展比例，默认 1 */
  flex?: number;
}>();

const panelStyle = computed(() => (props.flex ? { flex: String(props.flex) } : undefined));
</script>

<style scoped>
.module-name {
  flex: 0 0 auto;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
