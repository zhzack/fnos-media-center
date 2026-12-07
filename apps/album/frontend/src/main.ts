import { createApp } from 'vue';
import App from './App.vue';
import BaseScrollArea from './components/BaseScrollArea.vue';
// 开源设计令牌 Open Props (MIT)：按需引入，避免加载完整令牌集
import 'open-props/sizes';
import 'open-props/borders';
import 'open-props/easings';
import 'open-props/fonts';
import './assets/theme.css'; // 项目统一主题层：语义色板 + 兼容别名 + 基础类
import './assets/styles.css';
import './assets/scrollbar.css';

createApp(App)
  .component('ScrollArea', BaseScrollArea)
  .mount('#app');

if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}
