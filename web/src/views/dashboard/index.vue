<template>
  <div class="screen">
    <div v-if="gate !== 'ok'" class="gate">
      <div class="gate-card">
        <div class="gate-title">{{ gateTitle }}</div>
        <div class="gate-text">{{ gateText }}</div>
        <el-progress
          v-if="showProgress"
          :percentage="gateProgress"
          :stroke-width="8"
          class="gate-progress"
        />
        <el-button v-if="gate === 'error'" type="primary" :loading="booting" @click="boot">
          立即重试
        </el-button>
        <el-button :type="gate === 'error' ? undefined : 'primary'" @click="goHome">返回首页</el-button>
      </div>
    </div>

    <template v-else>
      <ScreenHeader
        @back-list="router.push('/')"
        @open-review="drawerRef?.open()"
        @open-history="historyRef?.open()"
        @open-settings="settingsRef?.open()"
      />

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
      <ModelDialog ref="settingsRef" />
    </template>
  </div>
</template>

<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router';
import HistoryDrawer from './components/HistoryDrawer.vue';
import HydraulicPanel from './components/HydraulicPanel.vue';
import InversionPanel from './components/InversionPanel.vue';
import ModelDialog from './components/ModelDialog.vue';
import OutputPanel from './components/OutputPanel.vue';
import ReviewDrawer from './components/ReviewDrawer.vue';
import ScreenHeader from './components/ScreenHeader.vue';
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import { useScreenStore } from '@/store/modules/screen';
import { entryAllowed } from '@/utils/faceState';

/**
 * 大屏主页：左侧 2×2 实时视图 + 右侧支架压力数据表，另有审核/历史抽屉与模型管理对话框。
 * 所选算法全部就绪前不渲染大屏，避免训练中直接输 URL 进入。
 *
 * 先只拉工作面列表做门禁判断；确认可进入后才建立 WebSocket / 激活工作面 /
 * 拉取曲面，避免被门禁挡住的 URL 仍产生实时通道和 OPC 切换副作用。
 */
const route = useRoute();
const router = useRouter();
const routeFaceId = computed(() => String(route.params.faceId || ''));

const store = useScreenStore();
const booting = ref(true);
const bootError = ref('');
const realtimeStarted = ref(false);
const currentFaceId = computed(() => store.faceId || routeFaceId.value);
const face = computed(() => store.faces.find((item) => item.id === currentFaceId.value));

type Gate = 'loading' | 'error' | 'missing' | 'blocked' | 'ok';
const gate = computed<Gate>(() => {
  if (booting.value) return 'loading';
  if (bootError.value) return 'error';
  if (!store.faces.length || !face.value) return 'missing';
  return entryAllowed(face.value) ? 'ok' : 'blocked';
});
const training = computed(() => face.value?.training);
const showProgress = computed(
  () => training.value?.state === 'running' && training.value.total > 0
);
const gateProgress = computed(() => {
  const t = training.value;
  if (!t) return 0;
  if (t.progress > 0) return Math.round(t.progress * 100);
  return Math.round((t.ready / Math.max(1, t.total)) * 100);
});
const gateTitle = computed(() => {
  if (gate.value === 'loading') return '正在加载工作面…';
  if (gate.value === 'error') return '服务连接失败';
  if (gate.value === 'missing') return '工作面不存在';
  if (face.value?.restart_required || face.value?.loaded === false) return '工作面暂不可进入';
  const t = training.value;
  if (t?.state === 'running') return '该工作面正在训练';
  if (t?.state === 'not_started') return '训练尚未提交';
  if (t?.state === 'partial' || t?.state === 'failed' || t?.state === 'cancelled') {
    return '训练未完成';
  }
  return '工作面暂不可进入';
});
const gateText = computed(() => {
  if (gate.value === 'loading') return '正在读取工作面训练状态…';
  if (gate.value === 'error') {
    return `读取工作面状态失败：${bootError.value}。请检查 serve 是否运行，页面会自动重试。`;
  }
  if (gate.value === 'missing') return '工作面不存在或已被删除，请返回首页刷新。';
  if (face.value?.restart_required || face.value?.loaded === false) {
    return '配置已保存，请返回首页重启 serve 后进入。';
  }
  const t = training.value;
  if (t?.state === 'running') {
    const detail = t.message ? `：${t.message}` : '';
    return `已就绪 ${t.ready}/${t.total}${detail}，全部完成后可进入大屏。`;
  }
  if (t?.state === 'not_started') {
    return '历史数据已保存，训练尚未开始；请返回首页点击“开始训练”。';
  }
  if (t?.state === 'failed') {
    return t.message
      ? `训练中断或失败：${t.message}；请返回首页重新训练。`
      : '训练中断或失败；请返回首页重新训练。';
  }
  if (t?.state === 'cancelled') {
    return '训练已取消；请返回首页重新训练。';
  }
  if (t?.state === 'partial') {
    return `已就绪 ${t.ready}/${t.total}；请返回首页重试未就绪算法。`;
  }
  if (!face.value?.model_ready) return '缺少切刀模型；请返回首页完成配置。';
  return '该工作面尚未完成训练，请返回首页查看。';
});

function goHome() {
  void router.push('/');
}

/** 只刷新工作面列表与训练状态，用于门禁轮询；失败时保留错误提示。 */
async function loadGate() {
  try {
    // 以 URL 里的工作面为准：store.faceId 可能是上一次大屏访问残留的值。
    await store.loadFaces(routeFaceId.value || store.faceId || undefined);
    bootError.value = '';
  } catch (e) {
    bootError.value = e instanceof Error ? e.message : '工作面列表加载失败';
  }
}

async function boot() {
  booting.value = true;
  await loadGate();
  booting.value = false;
}

// 训练完成后自动解除阻塞，不需要手动刷新；失败时也持续重试。
let gateTimer: number | undefined;
function stopGateTimer() {
  if (gateTimer) {
    window.clearInterval(gateTimer);
    gateTimer = undefined;
  }
}
function startGateTimer() {
  if (!gateTimer) gateTimer = window.setInterval(() => void loadGate(), 5000);
}

let surfaceTimer: number | undefined;
function stopSurfaceTimer() {
  if (surfaceTimer) {
    window.clearInterval(surfaceTimer);
    surfaceTimer = undefined;
  }
}
function startSurfaceTimer() {
  if (!surfaceTimer) surfaceTimer = window.setInterval(() => void store.loadSurface(), 30000);
}

/** 演示面进入大屏时让 mock 开始出刀；mock 没启动只提示，不阻塞大屏。 */
async function sendDemoStart() {
  if (face.value?.tag !== 'mock') return;
  try {
    const res = await api.startDemo(currentFaceId.value);
    if (res.mock_state === 'out_of_range') {
      ElMessage.warning(`mock 回放范围不含第 ${res.start_cut} 刀，未开始出刀`);
    }
  } catch (e) {
    ElMessage.warning(e instanceof Error ? e.message : 'mock 未连接，请先启动对应的 mock（40109 或 40086）');
  }
}

// 在同一大屏内切换工作面时，也要给新演示面发送开始指令；
// 首次进入由 startRealtime() 负责。
watch(currentFaceId, (id, previous) => {
  if (!id || id === previous || !realtimeStarted.value || gate.value !== 'ok') return;
  void sendDemoStart();
});

function startRealtime() {
  if (realtimeStarted.value) return;
  realtimeStarted.value = true;
  store.connect();
  void api.activateFace(currentFaceId.value).catch(() => undefined);
  void sendDemoStart();
  void store.loadOpcStatus();
  // 首屏曲面出来后再预取其他算法：切换算法时直接命中本地缓存，不必等后端递推
  void store.loadSurface().then(() => store.prefetchSurfaces());
  startSurfaceTimer();
}

watch(
  gate,
  (value) => {
    if (value === 'ok') {
      stopGateTimer();
      startRealtime();
      return;
    }
    stopSurfaceTimer();
    if (value === 'blocked' || value === 'missing' || value === 'error') startGateTimer();
    else stopGateTimer();
  },
  { immediate: true }
);

onMounted(() => {
  // 从别的面回到大屏时先清空上一个面遗留的实时/曲面状态（T10）：
  // 新面快照到达前面板应是空态，不能闪出上一个面的曲线与角标。
  store.resetFaceState();
  void boot();
});
onUnmounted(() => {
  stopGateTimer();
  stopSurfaceTimer();
  store.disconnect();
});

const drawerRef = ref<InstanceType<typeof ReviewDrawer>>();
const historyRef = ref<InstanceType<typeof HistoryDrawer>>();
const settingsRef = ref<InstanceType<typeof ModelDialog>>();
</script>

<style scoped>
.gate {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(160deg, #081726 0%, #060d18 45%, #04080e 100%);
  color: var(--screen-text);
}

.gate-card {
  width: min(520px, 90vw);
  padding: 28px 30px;
  border: 1px solid rgba(79, 195, 247, 0.28);
  border-radius: 12px;
  background: linear-gradient(165deg, rgba(14, 45, 78, 0.92), rgba(7, 18, 30, 0.95));
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.45);
  text-align: center;
}

.gate-title {
  font-size: 18px;
  font-weight: 700;
  color: #fff;
  letter-spacing: 0.5px;
}

.gate-text {
  margin: 12px 0 18px;
  color: #8fc7ee;
  font-size: 12px;
  line-height: 1.8;
}

.gate-progress {
  margin: 0 0 18px;
}
</style>
