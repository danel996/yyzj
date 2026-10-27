import Components from 'unplugin-vue-components/vite';
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers';
import path from 'path';

export default () => {
  return Components({
    resolvers: [
      // 自动注册 Element Plus 组件（保留 el- 前缀）
      // 样式由 main.ts 统一引入 element-plus/dist/index.css，避免按需样式覆盖自定义主题
      ElementPlusResolver({ importStyle: false })
    ],
    dts: path.resolve(import.meta.dirname, '../../src/types/components.d.ts')
  });
};
