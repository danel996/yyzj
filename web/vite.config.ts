import { defineConfig, loadEnv, type ConfigEnv, type UserConfig } from 'vite';
// Vite 8 的原生配置加载要求相对导入带扩展名
import createPlugins from './vite/plugins/index.ts';
import autoprefixer from 'autoprefixer';
import path from 'path';

export default defineConfig(({ mode }: ConfigEnv): UserConfig => {
  const env = loadEnv(mode, process.cwd());
  const backend = env.VITE_APP_BACKEND || 'http://127.0.0.1:8000';
  return {
    // 部署路径：由 FastAPI 托管在站点根路径，一般不需要改
    base: env.VITE_APP_CONTEXT_PATH || '/',
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src')
      },
      extensions: ['.mjs', '.js', '.ts', '.jsx', '.tsx', '.json', '.vue']
    },
    plugins: createPlugins(env, mode === 'production'),
    server: {
      host: '0.0.0.0',
      port: Number(env.VITE_APP_PORT || 5173),
      open: true,
      // 开发时把 /api 与 /ws 转发到 FastAPI（yyzj.server），避免跨域与 WebSocket 直连问题
      proxy: {
        '/api': {
          target: backend,
          changeOrigin: true
        },
        '/ws': {
          target: backend.replace(/^http/, 'ws'),
          ws: true,
          // 必须保留浏览器原始 Host/Origin：服务端会校验 WebSocket 的 Origin 与 Host 是否同源
          changeOrigin: false
        }
      }
    },
    css: {
      preprocessorOptions: {
        scss: {}
      },
      postcss: {
        plugins: [autoprefixer()]
      }
    },
    // 预编译体积较大的依赖，缩短开发态首屏
    optimizeDeps: {
      include: ['vue', 'pinia', 'axios', '@vueuse/core', 'echarts', 'echarts-gl', 'element-plus/es/components/**/css']
    },
    build: {
      outDir: 'dist',
      // echarts 体积较大，内网无 CDN，统一打进产物
      chunkSizeWarningLimit: 4096,
      rolldownOptions: {
        output: {
          // echarts/zrender 单独成块：大屏与刀号标定对话框（首页也会打开）共用它，
          // 不分组时 rolldown 会把运行时 __exportAll 塞进含 useECharts 的公共块，
          // 与 api 块循环引用，页面加载即报“__exportAll is not a function”
          codeSplitting: {
            groups: [{ name: 'echarts', test: /node_modules[\\/](echarts|zrender)[\\/]/ }]
          }
        }
      }
    }
  };
});
