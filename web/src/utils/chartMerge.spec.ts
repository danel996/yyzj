// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import * as echarts from 'echarts';

/**
 * 压力图“只更新数据”的前提：结构不变时用合并模式 setOption(series/xAxis)，
 * 图例勾选状态保留、曲线数据与最大点更新。这里用 ECharts 的 SSR 模式（无需 canvas）
 * 验证这个前提，防止升级 ECharts 后行为变化而没人发现。
 */
function option(data: (number | null)[], maxMark = true) {
  const maxIdx = data.reduce<number>((acc, v, i) => (v !== null && (acc < 0 || v > (data[acc] as number)) ? i : acc), -1);
  return {
    animation: false,
    legend: { data: ['RF_LSTM', '阈值'], selected: { 阈值: false } },
    xAxis: { type: 'category', data: data.map((_, i) => `#${i + 1}`) },
    yAxis: { type: 'value' },
    series: [
      {
        name: 'RF_LSTM', type: 'line', data,
        markPoint: maxMark && maxIdx >= 0 ? { data: [{ coord: [maxIdx, data[maxIdx]], value: String(data[maxIdx]) }] } : undefined
      },
      { name: '阈值', type: 'line', data: data.map(() => 40) }
    ]
  };
}

describe('ECharts 合并更新', () => {
  it('合并更新保留图例勾选，数据与最大点随之更新', () => {
    const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width: 400, height: 300 });
    chart.setOption(option([10, 20, 30, 20]), true);
    // 用户在图例里把“阈值”勾上
    chart.dispatchAction({ type: 'legendSelect', name: '阈值' });
    const before = (chart.getOption() as any).legend[0].selected;
    expect(before['阈值']).toBe(true);

    const next = option([10, 35, 30, 20]);
    chart.setOption({ xAxis: { data: next.xAxis.data }, series: next.series }, false);

    const after = chart.getOption() as any;
    expect(after.legend[0].selected['阈值']).toBe(true);                       // 勾选状态没有被重置
    expect(after.series[0].data).toEqual([10, 35, 30, 20]);                    // 数据已更新
    expect(after.series[0].markPoint.data[0].coord).toEqual([1, 35]);          // 最大点跟着移动
    chart.dispose();
  });

  it('整图重建（notMerge）会重置图例勾选——这正是结构不变时不该做的', () => {
    const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width: 400, height: 300 });
    chart.setOption(option([10, 20, 30, 20]), true);
    chart.dispatchAction({ type: 'legendSelect', name: '阈值' });
    chart.setOption(option([10, 35, 30, 20]), true);
    expect((chart.getOption() as any).legend[0].selected['阈值']).toBe(false);
    chart.dispose();
  });
});
