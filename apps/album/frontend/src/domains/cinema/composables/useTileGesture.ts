import { onBeforeUnmount, type Ref } from 'vue';

/** Delay before a single click toggles playback. A double click must be able to
 *  cancel it, otherwise the first click pauses the tile and the dblclick lands
 *  on a paused video (that was the "fullscreen but stuck paused" report). */
const SINGLE_CLICK_DELAY_MS = 200;

/**
 * Pointer gestures for one video-wall tile: click = play/pause, double click =
 * fullscreen that keeps playing. Extracted from `VideoWallTile.vue` so the
 * component stays under the repo's 500-line `.vue` gate.
 */
export function useTileGesture(opts: {
  rootRef: Ref<HTMLElement | null>;
  videoRef: Ref<HTMLVideoElement | null>;
  togglePlay: () => void;
}) {
  let clickTimer: ReturnType<typeof setTimeout> | null = null;

  function cancelPendingClick() {
    if (clickTimer !== null) {
      clearTimeout(clickTimer);
      clickTimer = null;
    }
  }

  async function toggleFullscreen() {
    const el = opts.rootRef.value;
    const v = opts.videoRef.value;
    if (!el) return;
    if (document.fullscreenElement) {
      await document.exitFullscreen().catch(() => {});
      return;
    }
    // Fullscreen must not stop playback: remember the state and resume after the
    // browser has moved the element (some engines fire `pause` on the transition).
    const wasPlaying = v ? !v.paused : false;
    try {
      await el.requestFullscreen();
    } catch {
      return;
    }
    if (wasPlaying && v && v.paused) void v.play().catch(() => {});
  }

  /** First click of a possible double click. */
  function onVideoClick() {
    if (clickTimer !== null) return;
    clickTimer = setTimeout(() => {
      clickTimer = null;
      opts.togglePlay();
    }, SINGLE_CLICK_DELAY_MS);
  }

  function onVideoDblClick() {
    cancelPendingClick();
    void toggleFullscreen();
  }

  onBeforeUnmount(cancelPendingClick);

  return { toggleFullscreen, onVideoClick, onVideoDblClick };
}
