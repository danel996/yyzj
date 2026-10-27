<template>
  <div class="screen">
    <ScreenHeader @open-review="drawerRef?.toggle()" />

    <div class="main-container">
      <!-- 左侧：上部液压支架，下部 3D 围岩压力反演 -->
      <div class="left-col">
        <HydraulicPanel class="hydraulic-cell" />
        <InversionPanel class="inversion-cell" />
      </div>

      <!-- 右侧：预警信息占满整列高度 -->
      <AlertList class="alerts-cell" />
    </div>

    <ReviewDrawer ref="drawerRef" />
  </div>
</template>

<script setup lang="ts">
import AlertList from './components/AlertList.vue';
import HydraulicPanel from './components/HydraulicPanel.vue';
import InversionPanel from './components/InversionPanel.vue';
import ReviewDrawer from './components/ReviewDrawer.vue';
import ScreenHeader from './components/ScreenHeader.vue';
import { useRealtime } from '@/composables/useRealtime';

/**
 * 大屏主页：看实测/预测对比、围岩压力 3D 反演、审核数据。
 * 版面为 顶栏 + 左侧（液压支架 / 3D 反演）+ 右侧（预警）+ 审核/模型抽屉；
 * 3D 反演由真实支架压力生成，不再使用随机模拟点。
 */
useRealtime();

const drawerRef = ref<InstanceType<typeof ReviewDrawer>>();
</script>
