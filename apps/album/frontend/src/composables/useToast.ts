import { ref } from 'vue';
import type { ToastItem } from '../types';

const toasts = ref<ToastItem[]>([]);
let nextId = 1;

export function useToast() {
  function showToast(
    message: string,
    kind: 'info' | 'warn' | 'error' | 'ok' = 'info',
    durationMs: number = 3000,
    undoAction?: () => Promise<void>
  ) {
    const id = nextId++;
    const item: ToastItem = { id, message, kind, durationMs, undoAction };
    toasts.value.push(item);
    if (durationMs > 0) {
      setTimeout(() => {
        removeToast(id);
      }, durationMs);
    }
  }

  function removeToast(id: number) {
    toasts.value = toasts.value.filter(t => t.id !== id);
  }

  return {
    toasts,
    showToast,
    removeToast,
  };
}
