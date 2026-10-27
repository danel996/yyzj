import { compression } from 'vite-plugin-compression2';

/**
 * 生产构建产物压缩（.gz / .br）。
 * 用 vite-plugin-compression2 而不是旧的 vite-plugin-compression：
 * 后者在 Vite 8（rolldown）下会把输出路径算成 `dist/<绝对路径>.gz`。
 */
export default function createCompression(env: Record<string, string>, isBuild: boolean) {
  const plugin: any[] = [];
  const { VITE_BUILD_COMPRESS } = env;
  if (!isBuild || !VITE_BUILD_COMPRESS) return plugin;

  const compressList = VITE_BUILD_COMPRESS.split(',');
  const algorithms: Array<'gzip' | 'brotliCompress'> = [];
  if (compressList.includes('gzip')) algorithms.push('gzip');
  if (compressList.includes('brotli')) algorithms.push('brotliCompress');
  if (algorithms.length) {
    plugin.push(
      compression({
        algorithms,
        // 小于 1KB 的文件压缩收益为负，直接跳过
        threshold: 1024
      })
    );
  }
  return plugin;
}
