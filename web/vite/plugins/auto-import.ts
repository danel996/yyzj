import AutoImport from 'unplugin-auto-import/vite';
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers';
import path from 'path';

export default () => {
  return AutoImport({
    // 自动导入 Vue / Pinia / VueUse 组合式 API
    imports: ['vue', 'pinia', '@vueuse/core'],
    // 与 components.ts 保持一致：不按需注入样式
    resolvers: [ElementPlusResolver({ importStyle: false })],
    vueTemplate: true,
    dts: path.resolve(import.meta.dirname, '../../src/types/auto-imports.d.ts')
  });
};
