import { createApp } from 'vue';

import ElementPlus from 'element-plus';
import zhCn from 'element-plus/es/locale/lang/zh-cn';
// Element Plus 深色变量 + 基础样式
import 'element-plus/theme-chalk/dark/css-vars.css';
import 'element-plus/dist/index.css';
// 大屏自定义样式
import './assets/styles/index.scss';
import './assets/styles/element.scss';

import App from './App.vue';
import store from './store';

const app = createApp(App);

app.use(store);
app.use(ElementPlus, { locale: zhCn });

app.mount('#app');
