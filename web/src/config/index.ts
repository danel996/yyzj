/** 全局常量：接口地址、实时通道、重连策略。 */

export const API_BASE = import.meta.env.VITE_APP_BASE_API || '/api/v1';

/** 实时通道同源直连：开发态由 Vite 代理到 FastAPI，生产态由 FastAPI 直接托管 */
export const WS_URL = (() => {
  const path = import.meta.env.VITE_APP_WS_PATH || '/ws/realtime';
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${location.host}${path}`;
})();

export const RECONNECT_MIN_DELAY = 1000;
export const RECONNECT_MAX_DELAY = 30000;

/** 审核抽屉无操作自动退出时间 */
export const DRAWER_IDLE_MS = 60000;
