import type BaseScrollArea from './components/BaseScrollArea.vue';

declare module 'vue' {
  export interface GlobalComponents {
    ScrollArea: typeof BaseScrollArea;
  }
}

export {};
