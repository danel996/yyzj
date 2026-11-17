/**
 * 3D 曲面所需的 echarts-gl 最小注册。
 *
 * `import 'echarts-gl'` 会一次性注册 bar3D / line3D / scatter3D / map3D 等
 * 全部 3D 图表；大屏只需要 grid3D + surface。
 */
import 'echarts-gl/lib/echarts-gl';
import 'echarts-gl/lib/component/grid3D';
import 'echarts-gl/lib/chart/surface';
