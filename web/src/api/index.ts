import axios, { AxiosError, type AxiosInstance } from 'axios';
import { API_BASE } from '@/config';
import type { CutDetail, CutSummary, FaceInfo, HistorySupport, ModelInfo, ModelList, ReviewList, Settings, SurfaceData, TrainRequest } from './types';

/** 服务端返回体里的 detail 可能是字符串，也可能是校验错误数组 */
type Detail = string | { msg?: string }[] | Record<string, unknown>;

const http: AxiosInstance = axios.create({
  baseURL: API_BASE,
  timeout: 20000,
  headers: { 'Content-Type': 'application/json' }
});

/** 当前工作面：所有 API 自动带 face 参数，组件不需要逐个传。 */
let activeFace = '';
export function setActiveFace(faceId: string) {
  activeFace = faceId || '';
}

http.interceptors.request.use((config) => {
  if (activeFace) {
    config.params = { ...(config.params || {}), face: activeFace };
  }
  return config;
});

function errorMessage(error: AxiosError<{ detail?: Detail }>): string {
  const detail = error.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail.length > 0) return detail.map((d) => d.msg ?? '').join('；');
  if (error.code === 'ECONNABORTED') return '请求超时，请检查服务端是否运行';
  if (!error.response) return '无法连接服务端，请检查网络或 pixi run serve';
  return `请求失败（${error.response.status}）`;
}

http.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: Detail }>) => Promise.reject(new Error(errorMessage(error)))
);

// ---------- 工作面 ----------
export const fetchFaces = () => http.get<FaceInfo[]>('/faces').then((r) => r.data);

/** 切换当前工作面；active 模式下服务端会停止旧 OPC 连接并启动新连接。 */
export const activateFace = (faceId: string) =>
  http.post('/faces/activate', null, { params: { face: faceId } }).then((r) => r.data);

// ---------- 数据审核 ----------
export const fetchReviewCuts = (status: string, limit = 200) =>
  http.get<ReviewList>('/review/cuts', { params: { status, limit } }).then((r) => r.data);

export const fetchReviewDetail = (cutNo: number) => http.get<CutDetail>(`/review/cuts/${cutNo}`).then((r) => r.data);

/** excludeSupports 传 null 表示保留质检自动剔除的支架，传数组则整体替换 */
export const approveCut = (cutNo: number, excludeSupports: number[] | null, reason?: string) =>
  http.post<CutSummary>(`/review/cuts/${cutNo}/approve`, { exclude_supports: excludeSupports, reason: reason || null }).then((r) => r.data);

export const rejectCut = (cutNo: number, reason: string) =>
  http.post<CutSummary>(`/review/cuts/${cutNo}/reject`, { reason }).then((r) => r.data);

export const batchApprove = (allPending = true, cutNos: number[] = []) =>
  http.post<{ approved: number }>('/review/batch-approve', { all_pending: allPending, cut_nos: cutNos }).then((r) => r.data);

export const batchReject = (allPending = true, cutNos: number[] = [], reason?: string) =>
  http.post<{ rejected: number }>('/review/batch-reject', { all_pending: allPending, cut_nos: cutNos, reason }).then((r) => r.data);

// ---------- 历史数据 ----------
export const fetchHistoryCuts = (limit = 20000) =>
  http.get<CutSummary[]>('/history/cuts', { params: { limit } }).then((r) => r.data);

/** 兼容旧服务端：没有 /history/* 时仍可用 /cuts 拉历史（带 172 个读数，较大）。 */
export const fetchCuts = (limit = 2000) =>
  http.get<CutSummary[]>('/cuts', { params: { limit } }).then((r) => r.data);

export const fetchHistorySupport = (support: number, limit = 20000) =>
  http.get<HistorySupport>(`/history/supports/${support}`, { params: { limit } }).then((r) => r.data);

export const fetchSurface = (limit = 300, algorithm = 'RF_LSTM') =>
  http.get<SurfaceData>('/surface', { params: { limit, algorithm } }).then((r) => r.data);

// ---------- 设置 / 模型 / 训练 ----------
export const fetchSettings = () => http.get<Settings>('/settings').then((r) => r.data);

export const putSettings = (patch: Partial<Settings>) => http.put<Settings>('/settings', patch).then((r) => r.data);

export const fetchModels = (algorithm?: string) =>
  http.get<ModelList>('/models', { params: algorithm ? { algorithm } : undefined }).then((r) => r.data);

export const activateModel = (version: string) => http.post<ModelInfo>(`/models/${version}/activate`).then((r) => r.data);

export const fetchTrainRequests = () => http.get<TrainRequest[]>('/train/requests').then((r) => r.data);

export const requestTrain = (mode: 'finetune' | 'full', algorithm?: string) =>
  http
    .post<{ id: number; status: string; algorithm?: string }>('/train', algorithm ? { mode, algorithm } : { mode })
    .then((r) => r.data);
