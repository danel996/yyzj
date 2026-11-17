import { createApp } from 'vue';

import { ElMessage } from 'element-plus';
// Element Plus 组件由 unplugin-vue-components 按需引入，这里只加载主题与全局样式。
// 语言由 App.vue 的 ElConfigProvider 统一提供。
import 'element-plus/theme-chalk/dark/css-vars.css';
import 'element-plus/dist/index.css';
// 大屏自定义样式
import './assets/styles/index.scss';
import './assets/styles/element.scss';

import App from './App.vue';
import router from './router';
import store from './store';

const app = createApp(App);

app.use(store);
app.use(router);

// 渲染期异常兜底：至少给出可见提示，避免页面静默白屏。
let errorToastAt = 0;
app.config.errorHandler = (error, _instance, info) => {
  console.error('[yyzj] 前端未捕获错误：', info, error);
  const now = Date.now();
  if (now - errorToastAt < 10000) return;
  errorToastAt = now;
  ElMessage.error('页面发生异常，若无法操作请刷新重试');
};

app.mount('#app');
