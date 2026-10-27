<template>
  <div class="stat-box">
    <span class="num" :class="level > 0 ? levelClass(level) : ''">{{ value }}</span>
    <span class="stat-label">{{ label }}</span>
  </div>
</template>

<script setup lang="ts">
import { levelClass } from '@/utils/format';

/** 统计块：数值 + 名称；level 为 1/2 时数值变橙/红（2 级闪烁），0 保持默认白 */
withDefaults(
  defineProps<{
    label: string;
    value: string;
    level?: number;
  }>(),
  { level: 0 }
);
</script>

<style scoped>
.stat-label {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
