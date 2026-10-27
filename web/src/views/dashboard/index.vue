<template>
  <div class="screen">
    <ScreenHeader @open-review="drawerRef?.toggle()" @open-history="historyRef?.open()" />

    <div class="main-container">
      <!-- 2×2 面板：上排支架压力曲线（实测/预测），下排围岩压力 3D 颜色映射（实测/预测） -->
      <div class="panel-grid">
        <HydraulicPanel mode="actual" class="panel-cell" />
        <HydraulicPanel mode="prediction" class="panel-cell" />
        <InversionPanel mode="actual" class="panel-cell" />
        <InversionPanel mode="prediction" class="panel-cell" />
      </div>
    </div>

    <ReviewDrawer ref="drawerRef" />
    <HistoryDrawer ref="historyRef" />
  </div>
</template>

<script setup lang="ts">
import HistoryDrawer from './components/HistoryDrawer.vue';
import HydraulicPanel from './components/HydraulicPanel.vue';
import InversionPanel from './components/InversionPanel.vue';
import ReviewDrawer from './components/ReviewDrawer.vue';
import ScreenHeader from './components/ScreenHeader.vue';
import { useRealtime } from '@/composables/useRealtime';
import { useScreenStore } from '@/store/modules/screen';

/**
 * 大屏主页：四面板实时视图 + 审核/模型抽屉 + 历史数据抽屉。
 * 版面为 顶栏 + 2×2 面板；预警信息合并到审核抽屉的「预警信息」页签。
 * 实测/预测的支架压力由服务端推送；3D 颜色映射由真实支架压力插值生成。
 */
useRealtime();

const store = useScreenStore();
let surfaceTimer: number | undefined;
onMounted(() => {
  void store.loadSurface();
  // 历史曲面每 30 秒刷新一次；实时曲线仍由 WebSocket 驱动
  surfaceTimer = window.setInterval(() => void store.loadSurface(), 30000);
});
onUnmounted(() => window.clearInterval(surfaceTimer));

const drawerRef = ref<InstanceType<typeof ReviewDrawer>>();
const historyRef = ref<InstanceType<typeof HistoryDrawer>>();
</script>
