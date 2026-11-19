import { describe, expect, it } from 'vitest';
import type { ModelVersion } from '@/api/types';
import {
  MODEL_PAGE_SIZE,
  activateMessage,
  activeVersionOf,
  algorithmsIn,
  clampPage,
  filterByAlgorithm,
  paginate,
  versionAlgorithm
} from './modelVersions';

function row(version: string, algorithm: string | undefined, status: ModelVersion['status'] = 'archived'): ModelVersion {
  return {
    version,
    algorithm: algorithm as string,
    status,
    mode: 'full',
    created_at: '2026-11-19 10:00:00',
    train_from_cut: 1,
    train_to_cut: 400,
    includes_sim: false,
    metrics: {}
  };
}

const items = [
  row('v0004', 'PINN', 'active'),
  row('v0003', 'LightGBM', 'active'),
  row('v0002', 'RF_LSTM', 'candidate'),
  row('v0001', 'RF_LSTM', 'active')
];

describe('模型版本列表', () => {
  it('旧数据没有 algorithm 字段时按 RF_LSTM', () => {
    expect(versionAlgorithm(row('v0001', undefined))).toBe('RF_LSTM');
  });

  it('算法按固定顺序列出（PINN 最后），不依赖列表顺序', () => {
    expect(algorithmsIn(items)).toEqual(['RF_LSTM', 'LightGBM', 'PINN']);
  });

  it('按算法筛选；空字符串表示全部', () => {
    expect(filterByAlgorithm(items, '').length).toBe(4);
    expect(filterByAlgorithm(items, 'RF_LSTM').map((r) => r.version)).toEqual(['v0002', 'v0001']);
    expect(filterByAlgorithm(items, 'PB_HGB')).toEqual([]);
  });

  it('分页与越界页码收回', () => {
    const many = Array.from({ length: 45 }, (_, i) => i);
    expect(paginate(many, 1)).toHaveLength(MODEL_PAGE_SIZE);
    expect(paginate(many, 3)).toEqual([40, 41, 42, 43, 44]);
    expect(clampPage(3, 45)).toBe(3);
    expect(clampPage(3, 10)).toBe(1);        // 筛选后只剩一页
    expect(clampPage(0, 0)).toBe(1);
  });

  it('当前在线版本按算法取，不会串到别的算法', () => {
    expect(activeVersionOf(items, 'RF_LSTM')?.version).toBe('v0001');
    expect(activeVersionOf(items, 'LightGBM')?.version).toBe('v0003');
    expect(activeVersionOf(items, 'PB_HGB')).toBeUndefined();
  });

  it('上线确认文案写明算法与被替换的在线版本', () => {
    const text = activateMessage(items[2], items);          // RF_LSTM v0002 候选
    expect(text).toContain('RF–LSTM v0002');
    expect(text).toContain('当前在线的 RF–LSTM v0001');
    expect(text).not.toContain('v0003');                    // 不能提到别的算法的在线版本
    expect(activateMessage(row('v0009', 'PB_HGB'), items)).toContain('PB–HGB 当前没有在线版本');
  });
});
