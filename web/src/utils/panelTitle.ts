import type { HydraulicCut, LiveReading, Prediction } from '@/api/types';

/**
 * 大屏面板的刀号口径（docs/大屏刀号口径与界面整改任务单.md）：
 *
 * 当前刀 K = 最近识别出的那一刀；做过刀号标定时取标定值。
 * 实测面板显示第 K 刀，预测面板显示第 K+1 刀（基准第 M 刀 = 库内末刀）。
 *
 * 该口径同时被 HydraulicPanel（标题/副标题）与 OutputPanel（同一刀对比）使用，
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

/** 实测面板标题：`第 K 刀 实测`；跳号且第 K 刀没有数据时 `第 K 刀 · 暂无数据`。 */
export function actualPanelTitle(
  cutNo: number | null,
  hasDataForCut: boolean
): string {
  if (cutNo === null) return '液压支架立柱压力';
  return hasDataForCut ? `第 ${cutNo} 刀` : `第 ${cutNo} 刀 · 暂无数据`;
}

/** 实测面板副标题（含推断角标）：
 *  有 live → `实时 · hh:mm:ss`；
 *  没有 live → 第 K 刀落库那一帧的时间与推进；
 *  跳号无数据 → 注明曲线显示的其实是第 M 刀（库内末刀）。 */
export function actualPanelSub(
  live: LiveReading | null | undefined,
  reading: HydraulicCut | null | undefined,
  cutNo: number | null,
  hasDataForCut: boolean,
  numbering: 'confirmed' | 'inferred' | null | undefined
): string {
  const badge = numbering === 'inferred' ? ' · 刀号推断中' : '';
  if (live) {
    const at = timeText(live.at);
    return `实时${at ? ` · ${at}` : ''}${badge}`;
  }
  if (cutNo !== null && !hasDataForCut) {
    const shown = reading?.cut_no;
    return shown !== undefined && shown !== cutNo
      ? `显示的是第 ${shown} 刀${badge}`
      : `暂无数据${badge}`;
  }
  if (!reading) return `等待服务端数据${badge}`;
  const parts = [`落库 · ${fmt(reading.distance_m, 1)} m`];
  const at = timeText(reading.cut_time);
  if (at) parts.push(at);
  return `${parts.join(' · ')}${badge}`;
}

/** 预测面板标题：`第 K+1 刀 预测`（K+1 = 预测目标刀）。 */
export function predictionPanelTitle(prediction: Prediction | null | undefined): string {
  const target = prediction?.target_cut;
  return typeof target === 'number' ? `第 ${target} 刀` : '液压支架立柱压力';
}

/** 预测面板副标题：`基准第 M 刀实测`；跨缺口时加“仅供参考”，编号推断时带角标。 */
export function predictionPanelSub(prediction: Prediction | null | undefined): string {
  if (!prediction) return '等待下一刀预测…';
  const parts = [`基准第 ${prediction.base_cut} 刀实测`];
  if (typeof prediction.gap_cuts === 'number' && prediction.gap_cuts > 0) {
    parts.push(`跨缺口 ${prediction.gap_cuts} 刀，仅供参考`);
  }
  if (prediction.numbering === 'inferred') parts.push('刀号推断中');
  return parts.join(' · ');
}

/** 输出面板表头：`#K 实测 vs #K 预测（基准 #K−1）`。 */
export function outputPanelSub(
  cutNo: number | null,
  numbering: 'confirmed' | 'inferred' | null | undefined
): string {
  const badge = numbering === 'inferred' ? ' · 刀号推断中' : '';
  if (cutNo === null) return `实测等待${badge}`;
  return `#${cutNo} 实测 vs #${cutNo} 预测（基准 #${cutNo - 1}）${badge}`;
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
