import type { ModelVersion } from '@/api/types';
import { ALGORITHM_SHORT, sortAlgorithms } from '@/constants/screen';

/** 模型版本列表每页条数：版本记录只增不减（含被驳回的），不分页会越来越长 */
export const MODEL_PAGE_SIZE = 20;

/** 版本所属算法；旧数据没有该字段时按 RF_LSTM（与后端迁移口径一致） */
export function versionAlgorithm(row: Pick<ModelVersion, 'algorithm'>): string {
  return row.algorithm || 'RF_LSTM';
}

export function algorithmShortText(name: string): string {
  return ALGORITHM_SHORT[name] ?? name;
}

/** 列表里出现过的算法，按固定顺序排列（用于筛选按钮） */
export function algorithmsIn(items: readonly ModelVersion[]): string[] {
  return sortAlgorithms([...new Set(items.map(versionAlgorithm))]);
}

/** algorithm 为空表示“全部” */
export function filterByAlgorithm(items: readonly ModelVersion[], algorithm: string): ModelVersion[] {
  return algorithm ? items.filter((row) => versionAlgorithm(row) === algorithm) : [...items];
}

export function paginate<T>(items: readonly T[], page: number, size: number = MODEL_PAGE_SIZE): T[] {
  const start = Math.max(0, (page - 1) * size);
  return items.slice(start, start + size);
}

/** 页码越界（筛选后条数变少）时收回到最后一页 */
export function clampPage(page: number, total: number, size: number = MODEL_PAGE_SIZE): number {
  const last = Math.max(1, Math.ceil(total / size));
  return Math.min(Math.max(1, page), last);
}

/** 该算法当前在线的版本；四个算法各有一个冠军，不能拿别的算法的版本比较 */
export function activeVersionOf(items: readonly ModelVersion[], algorithm: string): ModelVersion | undefined {
  return items.find((row) => row.status === 'active' && versionAlgorithm(row) === algorithm);
}

/** 上线确认文案：必须写明是哪个算法、替换的是哪个在线版本 */
export function activateMessage(row: ModelVersion, items: readonly ModelVersion[]): string {
  const algorithm = versionAlgorithm(row);
  const current = activeVersionOf(items, algorithm);
  const name = algorithmShortText(algorithm);
  const replaced = current ? `当前在线的 ${name} ${current.version} 将转为历史版本` : `${name} 当前没有在线版本`;
  return `确认上线 ${name} ${row.version}？${replaced}，可随时切回。`;
}
