import { defineStore } from 'pinia';
import * as api from '@/api';
import type {
  AlertItem,
  HydraulicCut,
  LiveMae,
  ModelInfo,
  Prediction,
  RealtimeMessage,
  Settings,
  Snapshot,
  SurfaceData
} from '@/api/types';
import { RECONNECT_MAX_DELAY, RECONNECT_MIN_DELAY, WS_URL } from '@/config';

/** 服务端尚未推送设置时的兜底值（与 config.toml 一致，审核默认 hybrid） */
const DEFAULT_SETTINGS: Settings = {
  review_mode: 'hybrid',
  auto_promote: true,
  train_every_n_cuts: 30,
  warn_mpa: 35,
  danger_mpa: 38
};

/**
 * 大屏的实时状态中心。
 *
 * 数据来源有两条：
 * - WebSocket /ws/realtime：快照、每刀读数、预测、评估、告警、审核/模型/设置变更；
 * - HTTP /api/v1：审核列表与详情、模型版本、训练请求。
 *
 * 组件只读取 store，不各自持有连接；推送到达后由计算属性/watch 驱动图表刷新。
 */
export const useScreenStore = defineStore('screen', () => {
  // ---------- 实时连接 ----------
  const connected = ref(false);
  /** 用户主动关闭实时连接（区别于网络异常后的自动重连） */
  const connectionPaused = ref(false);
  const nSupports = ref(172);
  const source = ref('-');
  const model = ref<ModelInfo | null>(null);
  const liveMae = ref<LiveMae | null>(null);
  const pendingCount = ref(0);
  /** 待审数是否已达积压阈值（服务端 pending_backlog），顶栏常亮告警 */
  const pendingBacklog = ref(false);
  const pendingThreshold = ref(50);
  const settings = ref<Settings>({ ...DEFAULT_SETTINGS });
  const reading = ref<HydraulicCut | null>(null);
  const prediction = ref<Prediction | null>(null);
  const alerts = ref<AlertItem[]>([]);
  /** 围岩压力 3D 曲面：最近 N 刀的实测/预测矩阵 */
  const surface = ref<SurfaceData | null>(null);
  let surfaceLoading = false;

  // ---------- 抽屉刷新信号 ----------
  /** 待审/审核结果变化时自增，抽屉据此重新拉列表 */
  const reviewTick = ref(0);
  /** 模型版本变化时自增，抽屉据此重新拉版本列表 */
  const modelTick = ref(0);
  const trainMessage = ref('');

  const warnMpa = computed(() => settings.value.warn_mpa);
  const dangerMpa = computed(() => settings.value.danger_mpa);

  // ---------- WebSocket ----------
  let socket: WebSocket | null = null;
  let reconnectTimer: number | undefined;
  let reconnectDelay = RECONNECT_MIN_DELAY;
  let manualClose = false;

  function applySettings(next: Settings) {
    settings.value = { ...next };
  }

  function applyPending(count: number) {
    pendingCount.value = count;
    if (count >= pendingThreshold.value) pendingBacklog.value = true;
    else if (count < pendingThreshold.value) pendingBacklog.value = false;
  }

  function applyBacklog(info: { pending_count?: number; pending_backlog?: boolean; pending_threshold?: number }) {
    if (typeof info.pending_threshold === 'number') pendingThreshold.value = info.pending_threshold;
    if (typeof info.pending_backlog === 'boolean') pendingBacklog.value = info.pending_backlog;
    if (typeof info.pending_count === 'number') applyPending(info.pending_count);
  }

  function pushReading(cut: HydraulicCut) {
    reading.value = cut;
  }

  function pushAlert(alert: AlertItem) {
    alerts.value.unshift(alert);
    if (alerts.value.length > 50) alerts.value.length = 50;
  }

  function applySnapshot(snapshot: Snapshot) {
    nSupports.value = snapshot.n_supports;
    source.value = snapshot.source || '-';
    model.value = snapshot.model;
    liveMae.value = snapshot.live_mae;
    applyBacklog(snapshot);
    applySettings(snapshot.settings || DEFAULT_SETTINGS);
    reading.value = snapshot.reading;
    prediction.value = snapshot.prediction;
    alerts.value = [...(snapshot.alerts || [])];
  }

  function handleMessage(message: RealtimeMessage) {
    switch (message.type) {
      case 'snapshot':
        applySnapshot(message.data as Snapshot);
        break;
      case 'reading':
        pushReading(message.data as HydraulicCut);
        break;
      case 'prediction':
        prediction.value = message.data as Prediction;
        break;
      case 'evaluation': {
        const data = message.data as { live?: LiveMae };
        if (data.live) liveMae.value = data.live;
        break;
      }
      case 'alert':
        pushAlert(message.data as AlertItem);
        break;
      case 'review_pending':
      case 'review_updated': {
        applyBacklog(message.data as { pending_count?: number; pending_backlog?: boolean });
        reviewTick.value += 1;
        break;
      }
      case 'model_updated':
        model.value = message.data as ModelInfo;
        modelTick.value += 1;
        break;
      case 'settings_updated':
        applySettings(message.data as Settings);
        break;
      case 'train_progress': {
        const data = message.data as { stage?: string; message?: string };
        trainMessage.value = data.message || data.stage || '';
        if (data.stage !== 'started') modelTick.value += 1;
        break;
      }
      default:
        // ping 等服务端心跳，无需处理
        break;
    }
  }

  function scheduleReconnect() {
    window.clearTimeout(reconnectTimer);
    reconnectTimer = window.setTimeout(() => connect(), reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_DELAY);
  }

  function connect() {
    manualClose = false;
    connectionPaused.value = false;
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return;
    const ws = new WebSocket(WS_URL);
    socket = ws;
    ws.onopen = () => {
      if (socket !== ws) return;   // 已被手动断开或新连接接管
      connected.value = true;
      reconnectDelay = RECONNECT_MIN_DELAY;
    };
    ws.onmessage = (event) => {
      if (socket !== ws) return;
      try {
        handleMessage(JSON.parse(event.data) as RealtimeMessage);
      } catch {
        // 非 JSON 报文（理论上没有）直接忽略，避免打断后续消息
      }
    };
    ws.onclose = () => {
      if (socket !== ws) return;   // 旧连接的关闭事件不影响当前开关状态
      connected.value = false;
      socket = null;
      if (!manualClose) scheduleReconnect();
    };
    ws.onerror = () => ws.close();
  }

  function disconnect() {
    manualClose = true;
    connectionPaused.value = true;
    window.clearTimeout(reconnectTimer);
    socket?.close();
    socket = null;
    connected.value = false;
  }

  // ---------- HTTP ----------
  async function loadSurface(limit = 300) {
    if (surfaceLoading) return;
    surfaceLoading = true;
    try {
      surface.value = await api.fetchSurface(limit);
    } catch {
      // 保留上一次曲面；服务端不可用时不要清空大屏
    } finally {
      surfaceLoading = false;
    }
  }

  async function saveSettings(patch: Partial<Settings>) {
    const next = await api.putSettings(patch);
    applySettings(next);
    return next;
  }

  return {
    // 状态
    connected,
    connectionPaused,
    nSupports,
    source,
    model,
    liveMae,
    pendingCount,
    pendingBacklog,
    pendingThreshold,
    settings,
    reading,
    prediction,
    alerts,
    surface,
    warnMpa,
    dangerMpa,
    reviewTick,
    modelTick,
    trainMessage,
    // 连接
    connect,
    disconnect,
    // 操作
    saveSettings,
    loadSurface,
    applyPending,
    applyBacklog
  };
});
