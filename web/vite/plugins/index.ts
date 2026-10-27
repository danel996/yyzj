import vue from '@vitejs/plugin-vue';
// Vite 8 的原生配置加载要求相对导入带扩展名（tsconfig 已开启 allowImportingTsExtensions）
import createAutoImport from './auto-import.ts';
import createComponents from './components.ts';
import createCompression from './compression.ts';

export default (viteEnv: Record<string, string>, isBuild = false) => {
  const plugins: any[] = [];
  plugins.push(vue());
  plugins.push(createAutoImport());
  plugins.push(createComponents());
  // 压缩插件只在生产构建时生效（由 env 开关控制）
  plugins.push(...createCompression(viteEnv, isBuild));
  return plugins;
};
