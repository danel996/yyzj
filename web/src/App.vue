<template>
  <el-config-provider :locale="zhCn" :size="'small'">
    <Dashboard />
  </el-config-provider>
</template>

<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn';
import Dashboard from '@/views/dashboard/index.vue';
</script>
