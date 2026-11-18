import { describe, expect, it } from 'vitest';
import { sortAlgorithms } from '@/constants/screen';
import { THRESHOLD_LEGEND, thresholdSeries, useThresholdToggle } from './thresholdLegend';

describe('sortAlgorithms', () => {
  it('PINN 排在最后，未登记算法排在已知算法之后', () => {
    expect(sortAlgorithms(['PINN', 'PB_HGB', 'RF_LSTM', 'X', 'LightGBM']))
      .toEqual(['RF_LSTM', 'LightGBM', 'PB_HGB', 'PINN', 'X']);
  });
});

describe('useThresholdToggle', () => {
  function fakeChart() {
    let handler: ((selected: Record<string, boolean>) => void) | null = null;
    return {
      onLegendSelectChanged: (fn: (selected: Record<string, boolean>) => void) => { handler = fn; },
      click: (selected: Record<string, boolean>) => handler?.(selected)
    };
  }

  it('默认隐藏阈值线，图例点击后记住开关', () => {
    const chart = fakeChart();
    const toggle = useThresholdToggle(chart);
    expect(toggle.selected()).toEqual({ [THRESHOLD_LEGEND]: false });
    chart.click({ [THRESHOLD_LEGEND]: true, RF_LSTM: false });
    expect(toggle.selected()).toEqual({ [THRESHOLD_LEGEND]: true });
    chart.click({ RF_LSTM: true });
    expect(toggle.visible.value).toBe(true);
  });

  it('阈值线 series 带预警/危险两条参考线', () => {
    const series = thresholdSeries(30, 40);
    expect(series.name).toBe(THRESHOLD_LEGEND);
    expect(series.markLine.data.map((item) => item.yAxis)).toEqual([30, 40]);
  });
});
