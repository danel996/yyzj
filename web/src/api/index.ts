import axios, { AxiosError, type AxiosInstance } from 'axios';
import { API_BASE } from '@/config';
import type {
  CutCorrectionPreview,
  CutCorrectionAnchor,
  AnchorApplyResult,
  CutAnchorInfo,
  CutDetail,
  CutSummary,
  DemoResetResult,
  DemoStartResult,
  FaceDetail,
  FaceConfigResponse,
  FacePayload,
  FaceSaveResult,
  FaceSummary,
  FaceValidation,
  HealthStatus,
  HistorySupport,
  Job,
  ModelInfo,
  ModelList,
  OpcFingerprint,
  OpcHeatmap,
  OpcMinuteRow,
  OpcMinutesBackfillResult,
  OpcStatus,
  OpcTestResult,
  ProcessStatus,
  ProfileSource,
  RecognizerList,
  RecognizerStatus,
  ReviewList,
  Settings,
  SurfaceData,
  SystemConfig,
  TrainRequest,
  XlsxSummary
} from './types';

/** 服务端返回体里的 detail 可能是字符串，也可能是校验错误数组 */
type Detail = string | { msg?: string }[] | Record<string, unknown>;

const http: AxiosInstance = axios.create({
  baseURL: API_BASE,
  // Let Axios choose JSON or multipart headers from the request body.
  timeout: 20000
});

/** 当前工作面：所有 API 自动带 face 参数，组件不需要逐个传。 */
let activeFace = '';
export function setActiveFace(faceId: string) {
  activeFace = faceId || '';
}

http.interceptors.request.use((config) => {
  if (activeFace) {
    // 显式传入的 face 优先；否则补当前工作面。
    config.params = { face: activeFace, ...(config.params || {}) };
  }
  return config;
});

function errorMessage(error: AxiosError<{ detail?: Detail }>): string {
  const detail = error.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail.length > 0) return detail.map((d) => d.msg ?? '').join('；');
  if (detail && typeof detail === 'object') {
    const obj = detail as Record<string, unknown>;
    if (typeof obj.message === 'string') return obj.message;
    if (Array.isArray(obj.errors) && obj.errors.length > 0) {
      return obj.errors.map((item) => (item as { message?: string }).message ?? '').filter(Boolean).join('；');
    }
  }
  if (error.code === 'ECONNABORTED') return '请求超时，请检查服务端是否运行';
  if (!error.response) return '无法连接服务端，请检查网络或 pixi run serve';
  return `请求失败（${error.response.status}）`;
}

http.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: Detail }>) => Promise.reject(new Error(errorMessage(error)))
);

// ---------- 工作面 ----------

/** OPC UA 连接概况（地址、设备/测点数量、最近采集与错误） */
export const fetchOpcStatus = () => http.get<OpcStatus>('/opc/status').then((r) => r.data);

/** 用当前表单参数测试 OPC 连接/NodeId 映射；不保存配置。 */
export const testOpc = (source: ProfileSource) =>
  http.post<OpcTestResult>('/opc/test', source).then((r) => r.data);

/** 切换当前工作面；active 模式下服务端会停止旧 OPC 连接并启动新连接。 */
export const activateFace = (faceId: string) =>
  http.post(`/faces/${encodeURIComponent(faceId)}/activate`).then((r) => r.data);

/** 演示面进入大屏：给 mock 发开始指令（从面的下一刀起、按演示出刀间隔回放）；mock 未启动时抛错。 */
export const startDemo = (faceId: string) =>
  http
    .post<DemoStartResult>('/opc/demo/start', null, { params: { face: faceId } })
    .then((r) => r.data);

/** 重新演示：把面库回滚到历史末刀并让 mock 回到等待开始；模型和历史数据保留。 */
export const resetDemo = (faceId: string) =>
  http
    .post<DemoResetResult>('/opc/demo/reset', null, {
      params: { face: faceId, confirm: faceId }
    })
    .then((r) => r.data);

/** 让指定工作面的 OPC 采集循环立即重连。 */
export const reconnectOpc = (faceId: string) =>
  http
    .post<{ face: string; requested: boolean; started: boolean }>(
      `/faces/${encodeURIComponent(faceId)}/opc/reconnect`
    )
    .then((r) => r.data);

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

/** 兼容旧服务端：没有 /history/* 时仍可用 /cuts 拉历史（带全量支架读数，较大）。 */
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
    .post<{ id: number; status: string; algorithms: string[] }>('/train',
                                                                algorithm ? { mode, algorithm } : { mode })
    .then((r) => r.data);

// ---------- 工作面配置 ----------
export const fetchFaceList = () => http.get<FaceSummary[]>('/faces').then((r) => r.data);

export const fetchFace = (id: string) =>
  http.get<FaceDetail>(`/faces/${encodeURIComponent(id)}`).then((r) => r.data);

export const fetchFaceConfig = (id: string) =>
  http.get<FaceConfigResponse>(`/faces/${encodeURIComponent(id)}/config`).then((r) => r.data);

export const updateFaceConfig = (id: string, section: string, data: Record<string, unknown>, revision?: number) =>
  http
    .put(`/faces/${encodeURIComponent(id)}/config/${encodeURIComponent(section)}`, { data, revision })
    .then((r) => r.data);

export const validateFace = (payload: FacePayload) =>
  http.post<FaceValidation>('/faces/validate', payload).then((r) => r.data);

export const createFace = (payload: FacePayload) =>
  http.post<FaceSaveResult>('/faces', payload).then((r) => r.data);

export const updateFace = (id: string, payload: FacePayload) =>
  http.put<FaceSaveResult>(`/faces/${encodeURIComponent(id)}`, payload).then((r) => r.data);

export const deleteFace = (id: string, deleteData = false) =>
  http
    .delete(`/faces/${encodeURIComponent(id)}`, {
      params: { confirm: id, delete_data: deleteData }
    })
    .then((r) => r.data);

/** 上传 xlsx 做体检预览：只在内存里解析，不落盘、不落库。 */
export const validateFaceXlsx = (file: File, faceId?: string) =>
  http
    .post<XlsxSummary>('/faces/validate-history', file, {
      params: { filename: file.name, ...(faceId ? { face_id: faceId } : {}) },
      headers: { 'Content-Type': 'application/octet-stream' },
      timeout: 120000
    })
    .then((r) => r.data);

/** 上传历史 xlsx 并直接写入本地库；每个工作面只允许一次。 */
export const importFaceXlsx = (id: string, file: File) =>
  http
    .post<XlsxSummary & { imported?: number }>(`/faces/${encodeURIComponent(id)}/history`, file, {
      params: { filename: file.name },
      headers: { 'Content-Type': 'application/octet-stream' },
      timeout: 120000
    })
    .then((r) => r.data);

export const bootstrapFace = (id: string, algorithms?: string[], force = false,
                              parallel?: boolean) =>
  http
    .post<{ job: Job }>(`/faces/${encodeURIComponent(id)}/bootstrap`,
                        { algorithms, force, parallel })
    .then((r) => r.data);

export const resetFace = (id: string) =>
  http
    .post(`/faces/${encodeURIComponent(id)}/reset`, { confirm: id })
    .then((r) => r.data);

// ---------- 识别模型 ----------
export const fetchRecognizers = () =>
  http.get<RecognizerList>('/recognizers').then((r) => r.data);

export const fetchFaceRecognizer = (id: string) =>
  http.get<RecognizerStatus>(`/faces/${encodeURIComponent(id)}/recognizer`).then((r) => r.data);

export const trainFaceRecognizer = (id: string, force = false) =>
  http
    .post<{ job: Job }>(`/faces/${encodeURIComponent(id)}/recognizer/train`, { force })
    .then((r) => r.data);

export const activateFaceRecognizer = (id: string, version: string) =>
  http
    .post(`/faces/${encodeURIComponent(id)}/recognizer/${encodeURIComponent(version)}/activate`)
    .then((r) => r.data);

export const useBuiltinRecognizer = (id: string) =>
  http
    .post(`/faces/${encodeURIComponent(id)}/recognizer/builtin`)
    .then((r) => r.data);

// ---------- 刀号标定（后端接口与表名仍为 anchor）/ 原始分钟证据 ----------
export const fetchCutAnchor = (id: string) =>
  http.get<CutAnchorInfo>(`/faces/${encodeURIComponent(id)}/anchor`).then((r) => r.data);

export const setCutAnchor = (
  id: string,
  body: { anchor_cut: number }
) =>
  http
    .post<AnchorApplyResult>(`/faces/${encodeURIComponent(id)}/anchor`, body)
    .then((r) => r.data);

export const fetchOpcMinutes = (start?: string, end?: string, limit = 20000, faceId?: string) =>
  http
    .get<{ face: string; items: OpcMinuteRow[] }>('/opc/minutes',
                                                  { params: { start, end, limit, face: faceId } })
    .then((r) => r.data);

/** 下载 OPC 分钟证据补录 xlsx 模板 */
export const fetchOpcMinutesTemplate = (faceId?: string) =>
  http.get<Blob>('/opc/minutes/template', {
    params: faceId ? { face: faceId } : undefined,
    responseType: 'blob'
  }).then((r) => r.data);

/** 上传 xlsx 补录 OPC 分钟证据；只写 opc_minutes，不计刀、不改 cuts */
export const uploadOpcMinutes = (file: File, faceId?: string) => {
  const form = new FormData();
  form.append('file', file);
  return http.postForm<OpcMinutesBackfillResult>('/opc/minutes', form, {
    params: faceId ? { face: faceId } : undefined
  }).then((r) => r.data);
};

/** 原始分钟证据的冻结体检：frozen=true 表示采集在写、数据源没动 */
export const fetchCutCorrection = (face: string) =>
  http.get<{ anchors: CutCorrectionAnchor[] }>('/opc/cut-correction', { params: { face } }).then(r => r.data);

export const fetchCutCorrectionTemplate = (faceId: string) =>
  http.get<Blob>('/opc/cut-correction/template', { responseType: 'blob', params: { face: faceId } }).then(r => r.data);

export const previewCutCorrection = (file: File, face: string) => {
  const form = new FormData();
  form.append('file', file);
  return http.postForm<CutCorrectionPreview>('/opc/cut-correction/preview', form, { params: { face } }).then(r => r.data);
};

export const applyCutCorrection = (preview: CutCorrectionPreview, face: string) =>
  http.post<CutCorrectionPreview>('/opc/cut-correction/apply',
    { anchors: preview.anchors, token: preview.token }, { params: { face } }).then(r => r.data);

export const fetchOpcFingerprint = (hours = 6, faceId?: string) =>
  http.get<OpcFingerprint>('/opc/fingerprint', { params: { hours, face: faceId } }).then((r) => r.data);

/** 刀号标定辅助热力图：默认以最近一条分钟证据为终点往前 hours 小时；给了 start/end 用起止时间 */
export const fetchOpcHeatmap = (
  faceId: string,
  params: { hours?: number; start?: string; end?: string; side?: 'left' | 'right' } = {}
) =>
  http
    .get<OpcHeatmap>('/opc/heatmap', { params: { face: faceId, ...params } })
    .then((r) => r.data);

/** 每个判断周期的判刀状态（为什么这一刀没跳号，看这里） */
export const fetchOpcDecisions = (faceId: string, limit = 50) =>
  http.get<{ face: string; items: Array<Record<string, unknown>> }>('/opc/decisions', {
    params: { face: faceId, limit }
  }).then((r) => r.data);

// ---------- 任务 / 训练器 / 系统 ----------
export const fetchJobs = (params: { face?: string; kind?: string; status?: string; limit?: number } = {}) =>
  http.get<Job[]>('/jobs', { params }).then((r) => r.data);

export const fetchJob = (id: number) => http.get<Job>(`/jobs/${id}`).then((r) => r.data);

export const cancelJob = (id: number) => http.post(`/jobs/${id}/cancel`).then((r) => r.data);

export const fetchJobLog = (id: number) =>
  http.get<{ job_id: number; text: string }>(`/jobs/${id}/log`).then((r) => r.data);

export const fetchTrainer = () =>
  http
    .get<{ running: boolean; process: ProcessStatus | null; queued: number; running_jobs: number }>('/trainer')
    .then((r) => r.data);

export const startTrainer = () => http.post('/trainer/start').then((r) => r.data);
export const stopTrainer = () => http.post('/trainer/stop').then((r) => r.data);

export const fetchSystemConfig = () => http.get<SystemConfig>('/system/config').then((r) => r.data);

export const updateSystemConfig = (section: string, data: Record<string, unknown>, revision?: number) =>
  http.put(`/system/config/${section}`, { data, revision }).then((r) => r.data);

export const resetAll = () =>
  http.post('/system/reset', { confirm: 'RESET-ALL' }).then((r) => r.data);

export const fetchSystemLog = (name: 'serve' | 'trainer') =>
  http.get<{ name: string; text: string }>('/system/logs', { params: { name } }).then((r) => r.data);

export const setMaintenance = (faceId: string, action: 'resume' | 'auto') =>
  http
    .post('/opc/maintenance', null, { params: { face: faceId, action } })
    .then((r) => r.data);

export const requestServeRestart = (reason: string) =>
  http
    .post<{ restarting: boolean; supervised: boolean; exit_code: number; boot_id: string }>(
      '/system/restart',
      { confirm: true, reason }
    )
    .then((r) => r.data);

export const fetchHealth = () => http.get<HealthStatus>('/healthz').then((r) => r.data);

// ---------- 导出：标准逐刀表，可直接从「历史数据」重新导入 ----------
/** 下载当前工作面的全部刀（xlsx）。显式带 face，避免依赖全局 activeFace。 */
export async function exportCuts(face?: string) {
  const res = await http.get('/export', {
    params: face ? { face } : undefined,
    responseType: 'blob',
    timeout: 300000
  });
  const disposition = String(res.headers['content-disposition'] || '');
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const filename = match ? decodeURIComponent(match[1]) : `逐刀表_${face || 'face'}.xlsx`;
  const url = URL.createObjectURL(res.data as Blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
