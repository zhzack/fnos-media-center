import { onBeforeUnmount, onMounted, type Ref } from 'vue';

function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
}

/**
 * Keyboard shortcuts bound to the focused tile. Registered on `window` because
 * a wall tile rarely holds DOM focus (clicking a video does not focus a
 * tabindex container in every browser), which made the old per-element
 * `@keydown` handler feel dead. Only the active tile reacts, so four tiles can
 * each listen without stealing keys from one another.
 */
export function useTileKeys(opts: {
  active: Ref<boolean>;
  videoRef: Ref<HTMLVideoElement | null>;
  togglePlay: () => void;
  toggleFullscreen: () => void;
  toggleMute: () => void;
  setVolume: (value: number) => void;
  volume: Ref<number>;
  bump: () => void;
}) {
  function onKey(ev: KeyboardEvent) {
    if (!opts.active.value || isTypingTarget(ev.target)) return;
    const v = opts.videoRef.value;
    if (!v) return;
    const key = ev.key;
    if (key === ' ' || key === 'Enter') {
      ev.preventDefault();
      opts.togglePlay();
    } else if (key === 'ArrowLeft') {
      ev.preventDefault();
      v.currentTime = Math.max(0, v.currentTime - 5);
    } else if (key === 'ArrowRight') {
      ev.preventDefault();
      v.currentTime = Math.min((v.duration || 0) - 1, v.currentTime + 5);
    } else if (key === 'ArrowUp') {
      ev.preventDefault();
      opts.setVolume(opts.volume.value + 0.1);
    } else if (key === 'ArrowDown') {
      ev.preventDefault();
      opts.setVolume(opts.volume.value - 0.1);
    } else if (key.toLowerCase() === 'm') {
      ev.preventDefault();
      opts.toggleMute();
    } else if (key.toLowerCase() === 'f') {
      ev.preventDefault();
      opts.toggleFullscreen();
    } else {
      return;
    }
    opts.bump();
  }

  onMounted(() => window.addEventListener('keydown', onKey));
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey));
}
