import { defineStore } from 'pinia';
import * as api from '@/api';
import type {
  AlertItem,
  AlgorithmSeries,
  AlgorithmStatus,
  FaceSummary,
  HydraulicCut,
  LiveMae,
  ModelInfo,
  OpcStatus,
  Prediction,
  RealtimeMessage,
  Settings,
  Snapshot,
  SurfaceData
} from '@/api/types';
import { RECONNECT_MAX_DELAY, RECONNECT_MIN_DELAY, wsUrl } from '@/config';
import { SURFACE_WINDOW_CUTS, algorithmText } from '@/constants/screen';

/** 服务端尚未推送设置时的兜底值（与 config.toml 一致，审核默认 hybrid） */
const DEFAULT_SETTINGS: Settings = {
  review_mode: 'hybrid',
  auto_promote: true,
  train_every_n_cuts: 30,
  warn_mpa: 35,
  danger_mpa: 38,
  algorithms: []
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
  const nSupports = ref(0);
  const source = ref('-');
  /** 可用工作面列表与当前面 */
  const faces = ref<FaceSummary[]>([]);
  const faceId = ref('');
  /** OPC UA 连接概况：顶栏胶囊与弹层 */
  const opcStatus = ref<OpcStatus | null>(null);
  const opcStatusError = ref('');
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
  /** 每个启用算法的版本/陈旧度（/status.algorithms 与 algorithms_updated） */
  const algorithms = ref<Record<string, AlgorithmStatus>>({});
  /** 面板勾选的算法集合：全局共享（预测面板、右侧输出、历史抽屉口径一致）。
   *  初始为空，由服务端 snapshot.settings.algorithms 初始化；只包含 config.toml 启用的算法。 */
  const selectedAlgorithms = ref<string[]>([]);
  /** 围岩压力 3D 曲面：最近 N 刀的实测/预测矩阵 */
  const surface = ref<SurfaceData | null>(null);
  /** 3D 工作面压力分布预测当前选择的算法 */
  const surfaceAlgorithm = ref('RF_LSTM');
  /** 各算法最近一次曲面数据：切换算法时先显示缓存，不必等后端重新递推 30 刀 */
  const surfaceCache = new Map<string, SurfaceData>();
  /** 当前算法首次加载中（有缓存时切换不进入 loading，避免曲面闪白） */
  const surfaceLoading = ref(false);
  let surfaceSeq = 0;

  // ---------- 抽屉刷新信号 ----------
  /** 待审/审核结果变化时自增，抽屉据此重新拉列表 */
  const reviewTick = ref(0);
  /** 模型版本变化时自增，抽屉据此重新拉版本列表 */
  const modelTick = ref(0);
  const trainMessage = ref('');

  const warnMpa = computed(() => settings.value.warn_mpa);
  const dangerMpa = computed(() => settings.value.danger_mpa);

  /** 服务端启用/可用的算法顺序（来自 config.toml [algorithm]）；缺 algorithms 状态时回退设置里的勾选集 */
  const algorithmOptions = computed<string[]>(() => {
    const keys = Object.keys(algorithms.value || {});
    if (keys.length) return keys;
    return settings.value.algorithms ?? [];
  });

  /** 主算法（RF_LSTM）那一条：顶层 values / 输出面板统计都以它为准 */
  const primarySeries = computed<AlgorithmSeries | null>(() => {
    const all = prediction.value?.series ?? [];
    if (!all.length) return null;
    return all.find((s) => s.algorithm === 'RF_LSTM')
      ?? all.find((s) => s.version === prediction.value?.model_version)
      ?? all[0];
  });

  /** 按面板勾选顺序过滤后的预测曲线；勾选的算法都没产出时不画任何曲线 */
  const predictionSeries = computed<AlgorithmSeries[]>(() => {
    const p = prediction.value;
    if (!p) return [];
    const all = p.series ?? [];
    if (!all.length) {
      // 兼容旧服务端：没有 series 时把顶层 values 当作主算法那一条。
      // 判有效性而不是长度：全 null 的 172 个值不是“有预测”。
      if (!p.values?.some((value) => value !== null)) return [];
      // 用户明确只选了其他算法时，不能拿未勾选的 RF_LSTM 顶替
      if (selectedAlgorithms.value.length && !selectedAlgorithms.value.includes('RF_LSTM')) return [];
      return [{ algorithm: 'RF_LSTM', title: algorithmText('RF_LSTM'),
                version: p.model_version ?? '-', values: p.values }];
    }
    const ordered = selectedAlgorithms.value
      .map((name) => all.find((s) => s.algorithm === name))
      .filter((s): s is AlgorithmSeries => Boolean(s));
    if (ordered.length) return ordered;
    // 有明确选择但都没命中（例如勾选的算法没有产出预测）→ 空态，
    // 不能回退到用户已经取消勾选的算法。
    if (selectedAlgorithms.value.length) return [];
    return primarySeries.value ? [primarySeries.value] : all.slice(0, 1);
  });

  function applySettings(next: Settings) {
    settings.value = { ...DEFAULT_SETTINGS, ...next };
    // 勾选集只能落在服务端启用的算法内（config.toml [algorithm]）
    const allowed = new Set(algorithmOptions.value);
    const picked = (next.algorithms ?? []).filter((name) => !allowed.size || allowed.has(name));
    if (picked.length) selectedAlgorithms.value = [...picked];
    else if (allowed.size) selectedAlgorithms.value = [...allowed];
    else selectedAlgorithms.value = [];
  }

  /** 写入面板勾选（全局共享）；失败时回滚本地选择 */
  async function setAlgorithms(list: string[]) {
    const allowed = new Set(algorithmOptions.value);
    const requested = list.length
      ? list
      : [selectedAlgorithms.value[0] ?? algorithmOptions.value[0] ?? 'RF_LSTM'];
    const picked = requested.filter((name) => !allowed.size || allowed.has(name));
    const nextList = picked.length ? picked : [...allowed];
    const prev = [...selectedAlgorithms.value];
    selectedAlgorithms.value = nextList;
    try {
      const next = await api.putSettings({ algorithms: nextList });
      applySettings(next);
      return next;
    } catch (error) {
      selectedAlgorithms.value = prev;
      throw error;
    }
  }

  // ---------- 工作面 ----------
  async function loadFaces(preferred?: string) {
    const list = await api.fetchFaceList();
    faces.value = list;
    const current = preferred || faceId.value || list.find((f) => f.default)?.id || list[0]?.id || '';
    if (current) {
      faceId.value = current;
      api.setActiveFace(current);
    }
    return list;
  }

  /** 拉取当前工作面的 OPC 概况；失败时保留上一次值并记录错误，避免顶栏闪烁。 */
  async function loadOpcStatus() {
    try {
      opcStatus.value = await api.fetchOpcStatus();
      opcStatusError.value = '';
    } catch (error) {
      opcStatusError.value = error instanceof Error ? error.message : String(error);
    }
  }

  /** 切换工作面：清空当前面的实时/曲面/审核缓存，重连 WebSocket。 */
  function setFace(id: string) {
    if (!id || id === faceId.value) return;
    const paused = connectionPaused.value;
    faceId.value = id;
    api.setActiveFace(id);
    // active 模式：通知服务端停止旧 OPC 连接并启动新连接；all 模式下仅更新默认面。
    void api.activateFace(id).catch(() => undefined);
    reading.value = null;
    prediction.value = null;
    alerts.value = [];
    liveMae.value = null;
    model.value = null;
    algorithms.value = {};
    surface.value = null;
    surfaceCache.clear();
    pendingCount.value = 0;
    pendingBacklog.value = false;
    opcStatus.value = null;
    opcStatusError.value = '';
    reviewTick.value += 1;
    modelTick.value += 1;
    disconnect();
    // 用户手动断开实时连接时，切换工作面不应强制重连。
    if (!paused) connect();
    void loadOpcStatus();
    void loadSurface();
  }

  async function init(initialFace?: string) {
    if (initialFace) {
      faceId.value = initialFace;
      api.setActiveFace(initialFace);
    }
    try {
      await loadFaces();
    } catch {
      // 列表页/路由会展示错误，实时连接仍尝试当前面。
    }
    if (initialFace) {
      faceId.value = initialFace;
      api.setActiveFace(initialFace);
      void api.activateFace(initialFace).catch(() => undefined);
    }
    connect();
    void loadOpcStatus();
  }

  // ---------- WebSocket ----------
  let socket: WebSocket | null = null;
  let reconnectTimer: number | undefined;
  let reconnectDelay = RECONNECT_MIN_DELAY;
  let manualClose = false;
  /** 当前连接已处理到的 per-face 消息序号；用于忽略重复、发现丢包 */
  let lastSeq = 0;
  /** 服务端每 20 秒一条 ping；超过 60 秒没有任何报文视为半开连接，主动重连。 */
  const WS_STALE_MS = 60000;
  let lastMessageAt = 0;
  let watchdogTimer: number | undefined;

  function stopWatchdog() {
    if (watchdogTimer) {
      window.clearInterval(watchdogTimer);
      watchdogTimer = undefined;
    }
  }

  function startWatchdog() {
    stopWatchdog();
    watchdogTimer = window.setInterval(() => {
      if (!socket || socket.readyState !== WebSocket.OPEN) return;
      if (Date.now() - lastMessageAt > WS_STALE_MS) {
        // close 会触发 onclose → 指数退避重连。
        socket.close();
      }
    }, 15000);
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

  /** 支架数一律以服务端/实际读数长度为准，不再假设固定 172 架 */
  function syncSupportCount(count: number | null | undefined) {
    if (typeof count === 'number' && count > 0) nSupports.value = count;
  }

  function pushReading(cut: HydraulicCut) {
    reading.value = cut;
    syncSupportCount(cut.values?.length);
  }

  function pushAlert(alert: AlertItem) {
    // snapshot 与增量消息可能都带同一条告警（快照构建期间发布），按内容去重。
    const key = `${alert.time}|${alert.level}|${alert.source ?? ''}|${alert.msg}`;
    if (alerts.value.some((item) => `${item.time}|${item.level}|${item.source ?? ''}|${item.msg}` === key)) return;
    alerts.value.unshift(alert);
    if (alerts.value.length > 50) alerts.value.length = 50;
  }

  function applySnapshot(snapshot: Snapshot) {
    if (snapshot.face_id && !faceId.value) {
      faceId.value = snapshot.face_id;
      api.setActiveFace(snapshot.face_id);
    }
    // 优先用快照声明的支架数；旧服务端没有该字段时从最新一刀读数长度推断
    syncSupportCount(snapshot.n_supports);
    syncSupportCount(snapshot.reading?.values?.length);
    source.value = snapshot.source || '-';
    model.value = snapshot.model;
    if (snapshot.algorithms) algorithms.value = { ...snapshot.algorithms };
    liveMae.value = snapshot.live_mae;
    applyBacklog(snapshot);
    applySettings(snapshot.settings || DEFAULT_SETTINGS);
    reading.value = snapshot.reading;
    prediction.value = snapshot.prediction;
    alerts.value = [...(snapshot.alerts || [])];
  }

  function handleMessage(message: RealtimeMessage) {
    // snapshot 自带宽高水位；其余消息用 per-face seq 忽略重复/检测缺口。
    if (message.type !== 'snapshot' && typeof message.seq === 'number') {
      if (message.seq <= lastSeq) return;
      if (lastSeq > 0 && message.seq > lastSeq + 1) {
        // 队列丢弃或网络断层：直接重连拿新快照，不尝试补历史增量。
        lastSeq = message.seq;
        socket?.close();
        return;
      }
      lastSeq = message.seq;
    }
    switch (message.type) {
      case 'snapshot': {
        const snapshot = message.data as Snapshot;
        applySnapshot(snapshot);
        lastSeq = Number(snapshot.last_seq ?? message.seq ?? 0);
        break;
      }
      case 'reading':
        pushReading(message.data as HydraulicCut);
        // 新刀到达立即刷新一次曲面；30 秒轮询继续作为兜底。
        void loadSurface();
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
        clearSurfaceCache();
        break;
      case 'algorithms_updated':
        algorithms.value = { ...(message.data as Record<string, AlgorithmStatus>) };
        clearSurfaceCache();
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
    const ws = new WebSocket(wsUrl(faceId.value));
    socket = ws;
    ws.onopen = () => {
      if (socket !== ws) return;   // 已被手动断开或新连接接管
      connected.value = true;
      reconnectDelay = RECONNECT_MIN_DELAY;
      lastMessageAt = Date.now();
      lastSeq = 0;
      startWatchdog();
    };
    ws.onmessage = (event) => {
      if (socket !== ws) return;
      lastMessageAt = Date.now();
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
      stopWatchdog();
      if (!manualClose) scheduleReconnect();
    };
    ws.onerror = () => ws.close();
  }

  function disconnect() {
    manualClose = true;
    connectionPaused.value = true;
    window.clearTimeout(reconnectTimer);
    stopWatchdog();
    socket?.close();
    socket = null;
    connected.value = false;
  }

  // ---------- HTTP ----------
  async function loadSurface(limit = SURFACE_WINDOW_CUTS, algorithm = surfaceAlgorithm.value) {
    surfaceAlgorithm.value = algorithm;
    const seq = ++surfaceSeq;
    const cached = surfaceCache.get(algorithm);
    if (cached) {
      // 该算法已加载过：立即切换曲面，再在后台刷新，用户不用盯着“等待预测曲面…”
      surface.value = cached;
      surfaceLoading.value = false;
    } else {
      surfaceLoading.value = true;
    }
    try {
      const data = await api.fetchSurface(limit, algorithm);
      surfaceCache.set(algorithm, data);
      // 只接受最后一次请求且算法仍是当前选择，快速切换算法时避免旧响应覆盖新曲面
      if (seq === surfaceSeq && surfaceAlgorithm.value === algorithm) surface.value = data;
    } catch {
      // 保留上一次曲面；服务端不可用时不要清空大屏
    } finally {
      if (seq === surfaceSeq) surfaceLoading.value = false;
    }
  }

  /** 后台预取其他算法的曲面：首屏渲染完成后调用，切换算法可直接出图。
   *  预取失败不影响主流程，切换时仍会按需请求。 */
  async function prefetchSurfaces(limit = SURFACE_WINDOW_CUTS) {
    const names = algorithmOptions.value.filter((name) => !surfaceCache.has(name));
    for (const name of names) {
      try {
        const data = await api.fetchSurface(limit, name);
        surfaceCache.set(name, data);
      } catch {
        // 忽略：页面仍可用，切换时重新请求
      }
    }
  }

  /** 模型/算法更新后旧曲面已失效，清空缓存避免切换时闪出旧版本的预测 */
  function clearSurfaceCache() {
    surfaceCache.clear();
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
    faces,
    faceId,
    opcStatus,
    opcStatusError,
    loadFaces,
    loadOpcStatus,
    setFace,
    init,
    model,
    algorithms,
    algorithmOptions,
    selectedAlgorithms,
    liveMae,
    pendingCount,
    pendingBacklog,
    pendingThreshold,
    settings,
    reading,
    prediction,
    predictionSeries,
    primarySeries,
    alerts,
    surface,
    surfaceAlgorithm,
    surfaceLoading,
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
    setAlgorithms,
    loadSurface,
    prefetchSurfaces,
    applyPending,
    applyBacklog
  };
});
