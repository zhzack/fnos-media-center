import { createApp } from 'vue';
import { createPinia } from 'pinia';
import App from './App.vue';
import { router } from './app/router';
import BaseScrollArea from './components/BaseScrollArea.vue';
// Open Props (MIT) + legacy theme + v2 tokens (dark default, light optional)
import 'open-props/sizes';
import 'open-props/borders';
import 'open-props/easings';
import 'open-props/fonts';
import './assets/theme.css';
import './design/tokens.css';
import './assets/styles.css';
import './assets/scrollbar.css';
import { initTheme } from './shared/theme';

initTheme();

createApp(App)
  .use(createPinia())
  .use(router)
  .component('ScrollArea', BaseScrollArea)
  .mount('#app');

if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}
