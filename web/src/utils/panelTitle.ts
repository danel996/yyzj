import type { HydraulicCut, LiveReading, Prediction } from '@/api/types';

/**
 * 大屏面板的刀号口径（2026-11-18 定稿）：
 *
 * 当前刀 K = 最近识别出的那一刀；做过刀号标定时取标定值。
 * 实测面板显示第 K 刀，预测面板显示第 K+1 刀（基准第 M 刀 = 库内末刀）。
 *
 * 该口径同时被 HydraulicPanel（标题/副标题）与 OutputPanel（当前刀实测 + 下一刀预测）使用，
 * 抽成纯函数便于三种情况（有 live / 没有 live / 跳号）单元测试。
 */

/** 当前刀 K：live 的刀号优先；无 live 时用预测目标倒推（标定后仍正确）；最后退回库内末刀。 */
export function currentCutNo(
  live: LiveReading | null | undefined,
  prediction: Prediction | null | undefined,
  reading: HydraulicCut | null | undefined
): number | null {
  if (typeof live?.cut_no === 'number') return live.cut_no;
  if (typeof prediction?.target_cut === 'number') return prediction.target_cut - 1;
  return reading?.cut_no ?? null;
}

/** 第 K 刀的推进距离：live 优先（标定后后端立即重推），否则取第 K 刀落库那一帧；都没有返回 null。 */
export function currentCutDistance(
  live: LiveReading | null | undefined,
  reading: HydraulicCut | null | undefined,
  cutNo: number | null
): number | null {
  if (typeof live?.distance_m === 'number') return live.distance_m;
  if (reading && cutNo !== null && reading.cut_no === cutNo) return reading.distance_m;
  return null;
}

/** 刀号后面跟推进距离：`第 K 刀 · 推进 363.3 m`；距离未知时只显示刀号。 */
function cutWithDistance(cutNo: number, distance: number | null | undefined): string {
  return typeof distance === 'number' && Number.isFinite(distance)
    ? `第 ${cutNo} 刀 · 推进 ${fmt(distance, 1)} m`
    : `第 ${cutNo} 刀`;
}

/** 实测面板标题：`第 K 刀 · 推进 X m`；跳号且第 K 刀没有数据时 `第 K 刀 · 暂无数据`。 */
export function actualPanelTitle(
  cutNo: number | null,
  hasDataForCut: boolean,
  distance: number | null = null
): string {
  if (cutNo === null) return '液压支架立柱压力';
  return hasDataForCut ? cutWithDistance(cutNo, distance) : `第 ${cutNo} 刀 · 暂无数据`;
}

/** 实测面板副标题：
 *  有 live → `实时 · hh:mm:ss`；
 *  没有 live → 第 K 刀落库那一帧的时间与推进；
 *  跳号无数据 → 注明曲线显示的其实是第 M 刀（库内末刀）。 */
export function actualPanelSub(
  live: LiveReading | null | undefined,
  reading: HydraulicCut | null | undefined,
  cutNo: number | null,
  hasDataForCut: boolean
): string {
  if (live) {
    const at = timeText(live.at);
    return `实时${at ? ` · ${at}` : ''}`;
  }
  if (cutNo !== null && !hasDataForCut) {
    const shown = reading?.cut_no;
    return shown !== undefined && shown !== cutNo ? `显示的是第 ${shown} 刀` : '暂无数据';
  }
  if (!reading) return '等待服务端数据';
  // 推进距离已在标题里，这里只给落库时间
  const at = timeText(reading.cut_time);
  return at ? `落库 · ${at}` : '落库';
}

/** 预测面板标题：`第 K+1 刀 · 推进 X m`（K+1 = 预测目标刀，距离为目标刀推进距离）。 */
export function predictionPanelTitle(prediction: Prediction | null | undefined): string {
  const target = prediction?.target_cut;
  return typeof target === 'number'
    ? cutWithDistance(target, prediction?.target_distance_m)
    : '液压支架立柱压力';
}

/** 预测面板副标题：`基准第 M 刀实测`；跨缺口时加“仅供参考”。 */
export function predictionPanelSub(prediction: Prediction | null | undefined): string {
  if (!prediction) return '等待下一刀预测…';
  const parts = [`基准第 ${prediction.base_cut} 刀实测`];
  if (typeof prediction.gap_cuts === 'number' && prediction.gap_cuts > 0) {
    parts.push(`跨缺口 ${prediction.gap_cuts} 刀，仅供参考`);
  }
  return parts.join(' · ');
}

/** 输出面板表头：`#K 实测 vs #N 预测（基准 #M）`，N/M 取实际预测目标与基准刀。 */
export function outputPanelSub(cutNo: number | null, prediction: Prediction | null | undefined): string {
  if (!prediction || typeof prediction.target_cut !== 'number') return '等待下一刀预测…';
  if (cutNo === null) return `#${prediction.target_cut} 预测（基准 #${prediction.base_cut}）`;
  return `#${cutNo} 实测 vs #${prediction.target_cut} 预测（基准 #${prediction.base_cut}）`;
}

/** 只取“时:分:秒”，兼容 'YYYY-MM-DD HH:MM:SS' 与 ISO 字符串。 */
export function timeText(value?: string | null): string {
  if (!value) return '';
  const match = String(value).match(/(\d{2}):(\d{2}):(\d{2})/);
  return match ? `${match[1]}:${match[2]}:${match[3]}` : '';
}

function fmt(value: number | null | undefined, digits = 1): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '-';
}
