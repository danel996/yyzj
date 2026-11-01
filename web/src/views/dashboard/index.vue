<template>
  <div class="screen">
    <ScreenHeader @open-review="drawerRef?.toggle()" @open-history="historyRef?.open()" @open-settings="settingsRef?.open()" />

    <div class="main-container">
      <!-- 左侧 2×2 面板：上排支架压力曲线（实测/预测），下排围岩压力 3D 颜色映射（实测/预测） -->
      <div class="panel-grid">
        <HydraulicPanel mode="actual" class="panel-cell" />
        <HydraulicPanel mode="prediction" class="panel-cell" />
        <InversionPanel mode="actual" class="panel-cell" />
        <InversionPanel mode="prediction" class="panel-cell" />
      </div>
      <!-- 右侧支架立柱压力数据表：每个支架的上一刀实测 / 下一刀预测 -->
      <OutputPanel class="output-cell" />
    </div>

    <ReviewDrawer ref="drawerRef" />
    <HistoryDrawer ref="historyRef" />
    <ModelDrawer ref="settingsRef" />
  </div>
</template>

<script setup lang="ts">
import HistoryDrawer from './components/HistoryDrawer.vue';
import HydraulicPanel from './components/HydraulicPanel.vue';
import InversionPanel from './components/InversionPanel.vue';
import ModelDrawer from './components/ModelDrawer.vue';
import OutputPanel from './components/OutputPanel.vue';
import ReviewDrawer from './components/ReviewDrawer.vue';
import ScreenHeader from './components/ScreenHeader.vue';
import { useRealtime } from '@/composables/useRealtime';
import { useScreenStore } from '@/store/modules/screen';

/**
 * 大屏主页：左侧 2×2 实时视图 + 右侧支架立柱压力数据表，另有审核/模型/历史抽屉。
 * 左右宽度比例为 4:1；压力表可切换实测/预测/全部。
 */
useRealtime();

const store = useScreenStore();
let surfaceTimer: number | undefined;
onMounted(() => {
  // 首屏曲面出来后再预取其他算法：切换算法时直接命中本地缓存，不必等后端递推
  void store.loadSurface().then(() => store.prefetchSurfaces());
  // 历史曲面每 30 秒刷新一次；实时曲线仍由 WebSocket 驱动
  surfaceTimer = window.setInterval(() => void store.loadSurface(), 30000);
});
onUnmounted(() => window.clearInterval(surfaceTimer));

const drawerRef = ref<InstanceType<typeof ReviewDrawer>>();
const historyRef = ref<InstanceType<typeof HistoryDrawer>>();
const settingsRef = ref<InstanceType<typeof ModelDrawer>>();
</script>
