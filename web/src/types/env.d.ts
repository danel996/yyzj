/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_APP_ENV: string;
  readonly VITE_APP_CONTEXT_PATH: string;
  readonly VITE_APP_PORT: string;
  readonly VITE_APP_BACKEND: string;
  readonly VITE_APP_BASE_API: string;
  readonly VITE_APP_WS_PATH: string;
  readonly VITE_BUILD_COMPRESS: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare module '*.vue' {
  import type { DefineComponent } from 'vue';
  const component: DefineComponent<{}, {}, any>;
  export default component;
}

// echarts-gl 通过副作用导入注册 scatter3D / grid3D，本身不提供类型声明
declare module 'echarts-gl';
