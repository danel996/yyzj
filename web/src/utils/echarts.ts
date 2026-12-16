/**
 * ECharts 按需注册。
 *
 * 大屏只用到折线、散点、热力图（刀号标定）、markLine、markPoint、dataZoom、visualMap、
 * tooltip、legend 与 graphic；3D 曲面在 InversionPanel 里通过 utils/echarts-gl 单独注册。
 * 这样避免把完整的 echarts（含 map/bar/pie/gauge 等）打进大屏 chunk。
 */
import * as echarts from 'echarts/core';
import { CustomChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  AxisPointerComponent,
  DataZoomComponent,
  DatasetComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  MarkPointComponent,
  TooltipComponent,
  VisualMapComponent
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  CustomChart,
  HeatmapChart,
  LineChart,
  ScatterChart,
  AxisPointerComponent,
  DataZoomComponent,
  DatasetComponent,
  GraphicComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  MarkPointComponent,
  TooltipComponent,
  VisualMapComponent,
  CanvasRenderer
]);

export default echarts;
