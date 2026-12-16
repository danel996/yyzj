/** HTTP 与 WebSocket 使用同一部署地址；开发时由 Vite 转发。 */
export const API_BASE = import.meta.env.VITE_APP_BASE_API || '/api/v1';
export const RECONNECT_MIN_DELAY = 1000;
export const RECONNECT_MAX_DELAY = 30000;
export const DRAWER_IDLE_MS = 5 * 60 * 1000;

export function wsUrl(faceId: string): string {
  const url = new URL(import.meta.env.VITE_APP_WS_PATH || '/ws/realtime', window.location.href);
  url.protocol = url.protocol === 'https:' || url.protocol === 'wss:' ? 'wss:' : 'ws:';
  if (faceId) url.searchParams.set('face', faceId);
  return url.toString();
}
