import { onBeforeUnmount, ref, watch, type Ref } from 'vue';

/** Idle time before a playing tile fades its title bar and control bar away.
 *  A wall of four always-on control bars is visually noisy, so the chrome only
 *  shows while the pointer is active over that tile (or while it is paused). */
const IDLE_MS = 2600;

export function useAutoHideChrome(opts: { playing: Ref<boolean>; ready: Ref<boolean> }) {
  const chromeVisible = ref(true);
  let timer: ReturnType<typeof setTimeout> | null = null;

  function clearTimer() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function schedule() {
    clearTimer();
    // A paused tile keeps its controls: nothing is moving, so hiding the only
    // affordance that resumes playback would just look broken.
    if (!opts.playing.value) return;
    timer = setTimeout(() => {
      timer = null;
      chromeVisible.value = false;
    }, IDLE_MS);
  }

  /** Pointer/keyboard activity on this tile: reveal, then restart the idle clock. */
  function bump() {
    chromeVisible.value = true;
    schedule();
  }

  watch(opts.playing, () => {
    chromeVisible.value = true;
    schedule();
  });

  watch(opts.ready, (ready) => {
    if (ready) return;
    clearTimer();
    chromeVisible.value = true;
  });

  onBeforeUnmount(clearTimer);

  return { chromeVisible, bump };
}
