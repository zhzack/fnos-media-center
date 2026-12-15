/**
 * Deterministic single-click vs double-click disambiguator for the video stage.
 *
 * Why a bare 180ms setTimeout fails on Windows/Chrome:
 * OS double-click thresholds are 500ms, so a natural 200-350ms double-click
 * fires click #1's timer (pausing the video) BEFORE `dblclick` arrives, then
 * `dblclick` cancels click #2's timer — leaving the video paused right after
 * entering or exiting fullscreen.
 *
 * This controller fixes both regimes:
 * 1. Ignores `ev.detail >= 2` in `onClick` (cancels pending timer immediately).
 * 2. If click #1's timer already fired within the OS double-click window
 *    (`rollbackWindowMs`) before `dblclick` arrived, `onDblClick` immediately
 *    invokes `onRollbackSingleClick()` so playback state is untouched.
 */

export interface StageClickOptions {
  singleClickDelayMs?: number;
  rollbackWindowMs?: number;
  now?: () => number;
  setTimer?: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
  clearTimer?: (id: ReturnType<typeof setTimeout>) => void;
  dismissOverlay?: () => boolean;
  onSingleClick: () => void;
  onRollbackSingleClick: () => void;
  onDoubleClick: () => void;
}

export function createStageClickController(opts: StageClickOptions) {
  const delayMs = opts.singleClickDelayMs ?? 260;
  const rollbackMs = opts.rollbackWindowMs ?? 600;
  const now = opts.now ?? (() => Date.now());
  const schedule = opts.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
  const cancel = opts.clearTimer ?? ((id) => clearTimeout(id));

  let timer: ReturnType<typeof setTimeout> | null = null;
  let lastSingleToggleAt = 0;

  function cancelPending() {
    if (timer !== null) {
      cancel(timer);
      timer = null;
    }
  }

  function onClick(ev?: Pick<MouseEvent, 'detail'>) {
    const detail = ev?.detail ?? 1;
    // 2nd+ click of a multi-click sequence must never schedule a play/pause toggle
    if (detail >= 2) {
      cancelPending();
      return;
    }
    if (opts.dismissOverlay?.()) {
      cancelPending();
      lastSingleToggleAt = 0;
      return;
    }
    cancelPending();
    timer = schedule(() => {
      timer = null;
      lastSingleToggleAt = now();
      opts.onSingleClick();
    }, delayMs);
  }

  function onDblClick() {
    cancelPending();
    if (lastSingleToggleAt > 0 && now() - lastSingleToggleAt <= rollbackMs) {
      lastSingleToggleAt = 0;
      opts.onRollbackSingleClick();
    }
    opts.onDoubleClick();
  }

  function dispose() {
    cancelPending();
    lastSingleToggleAt = 0;
  }

  return { onClick, onDblClick, dispose };
}
