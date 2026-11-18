/**
 * 预警/危险阈值线的图例开关：大屏实测/预测曲线与历史图共用。
 * - 阈值线挂在一条无数据的独立 series 上，图例点击它只隐藏/显示阈值线，不影响其他曲线；
 * - 默认不显示；图表每次 notMerge 重绘都会重置图例选择，所以用 legendselectchanged 记住开关状态。
 */
import { ref } from 'vue';

/** 阈值线 series / 图例项名称 */
export const THRESHOLD_LEGEND = '阈值线';

/** 图例里显示的文字 */
export const THRESHOLD_LEGEND_TEXT = '预警/危险线';

/** 图例项：红色虚线图标，与实际参考线外观一致 */
export const thresholdLegendItem = {
  name: THRESHOLD_LEGEND,
  icon: 'path://M0,4L6,4L6,6L0,6Z M9,4L15,4L15,6L9,6Z M18,4L24,4L24,6L18,6Z',
  itemStyle: { color: '#ff1744' }
};

/** 预警（橙）/ 危险（红）两条虚线 markLine */
export function thresholdMarkLine(warnMpa: number, dangerMpa: number) {
  return {
    silent: true,
    // 固定参考线：关闭进场与刷新动画，曲线每次更新时它们不再重画
    animation: false,
    symbol: 'none',
    lineStyle: { type: 'dashed' as const },
    label: { fontSize: 9 },
    data: [
      {
        name: '预警',
        yAxis: warnMpa,
        lineStyle: { color: '#ff9100' },
        label: { color: '#ff9100', position: 'insideEndBottom', padding: [1, 3], formatter: `预警 ${warnMpa}` }
      },
      {
        name: '危险',
        yAxis: dangerMpa,
        lineStyle: { color: '#ff1744' },
        label: { color: '#ff1744', position: 'insideEndTop', padding: [1, 3], formatter: `危险 ${dangerMpa}` }
      }
    ]
  };
}

/** 承载阈值线的不可见 series */
export function thresholdSeries(warnMpa: number, dangerMpa: number) {
  return {
    name: THRESHOLD_LEGEND,
    type: 'line' as const,
    data: [],
    silent: true,
    legendHoverLink: false,
    animation: false,
    itemStyle: { color: '#ff1744' },
    z: 1,
    markLine: thresholdMarkLine(warnMpa, dangerMpa)
  };
}

/** 图例悬浮提示 */
export function thresholdLegendTooltip(warnMpa: number, dangerMpa: number) {
  return `预警 ${warnMpa} / 危险 ${dangerMpa} MPa<br>点击隐藏/显示`;
}

interface LegendChart {
  onLegendSelectChanged: (handler: (selected: Record<string, boolean>) => void) => void;
}

/** 记住某个图表的阈值线开关（默认隐藏），重绘时通过 legend.selected 回填 */
export function useThresholdToggle(chart: LegendChart) {
  const visible = ref(false);
  chart.onLegendSelectChanged((selected) => {
    if (THRESHOLD_LEGEND in selected) visible.value = selected[THRESHOLD_LEGEND];
  });
  return {
    visible,
    selected: () => ({ [THRESHOLD_LEGEND]: visible.value })
  };
}
