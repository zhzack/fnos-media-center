import { computed, ref, type Ref } from 'vue';
import { movieApi } from '../../../api/movieApi';
import type { MovieItem } from '../../../types';
import { isSplitDrag, readSplitDragData } from './useSplitDrag';
import type { LeafRect } from './useWallLayout';

/** Three outcomes for a drag over the wall: open the film in a new pane, swap it
 *  into the pane under the pointer, or trade places with another pane. */
export type DropMode = 'add' | 'replace' | 'swap';

export interface DropHooks {
  rootRef: Ref<HTMLElement | null>;
  /** Pane rectangles, normalised inside the host. */
  rects: () => LeafRect[];
  mainId: string;
  add(movie: MovieItem, epIdx: number): void;
  replace(slotId: string, movie: MovieItem, epIdx: number): void;
  /** Trade two panes' places in the tree; the films keep playing. */
  swap(fromId: string, toId: string): void;
  fail(msg: string): void;
}

/** Movement before a press on a badge becomes a drag: below this a click still
 *  means "focus this pane". */
const DRAG_SLOP_PX = 6;

/**
 * Drop handling for the split host. A playlist row drag answers "add or
 * replace" by where it is released; a pane dragged by its number badge answers
 * "which pane do I trade places with".
 *
 * The pane drag is driven by pointer events rather than HTML5 drag-and-drop on
 * purpose: a drag handle sitting on top of a <video> would otherwise depend on
 * the browser starting a native drag, which it refuses to do in some embedded
 * and headless renderers — the gesture then quietly turns into a click on the
 * film. Pointer events behave the same on mouse, pen and touch.
 */
export function useSplitDrop(hooks: DropHooks) {
  const depth = ref(0);
  const targetId = ref('');
  const mode = ref<DropMode>('add');
  /** Slot currently dragged by its badge; empty for playlist drags. */
  const paneFrom = ref('');

  const visible = computed(() => depth.value > 0 || Boolean(paneFrom.value));
  const targetRect = computed(() => hooks.rects().find((r) => r.slotId === targetId.value) || null);

  function paneAt(x: number, y: number): string {
    const box = hooks.rootRef.value?.getBoundingClientRect();
    if (!box || !box.width || !box.height) return hooks.mainId;
    const nx = (x - box.left) / box.width;
    const ny = (y - box.top) / box.height;
    const hit = hooks.rects().find((r) => nx >= r.x && nx <= r.x + r.w && ny >= r.y && ny <= r.y + r.h);
    return hit?.slotId || hooks.mainId;
  }

  function aim(x: number, y: number, shift = false) {
    const id = paneAt(x, y);
    targetId.value = id;
    // Shift is the escape hatch: over a side pane it would otherwise replace.
    mode.value = paneFrom.value ? 'swap' : shift || id === hooks.mainId ? 'add' : 'replace';
  }

  // --- dragging a pane by its badge ------------------------------------------
  let pressed: { id: string; x0: number; y0: number; moved: boolean } | null = null;

  function badgePointerDown(ev: PointerEvent, slotId: string) {
    if (ev.button !== 0) return;
    // The pane is a video: letting the press reach it would pause or seek it.
    ev.preventDefault();
    ev.stopPropagation();
    pressed = { id: slotId, x0: ev.clientX, y0: ev.clientY, moved: false };
    window.addEventListener('pointermove', onBadgeMove);
    window.addEventListener('pointerup', onBadgeUp);
    window.addEventListener('pointercancel', onBadgeCancel);
  }

  function onBadgeMove(ev: PointerEvent) {
    if (!pressed) return;
    if (!pressed.moved) {
      if (Math.hypot(ev.clientX - pressed.x0, ev.clientY - pressed.y0) < DRAG_SLOP_PX) return;
      pressed.moved = true;
      paneFrom.value = pressed.id;
      targetId.value = pressed.id;
      mode.value = 'swap';
    }
    aim(ev.clientX, ev.clientY);
  }

  function onBadgeUp(ev: PointerEvent) {
    const pressedNow = pressed;
    clearBadgeDrag();
    if (!pressedNow?.moved) return;
    const to = paneAt(ev.clientX, ev.clientY);
    if (to && to !== pressedNow.id) hooks.swap(pressedNow.id, to);
  }

  function onBadgeCancel() {
    clearBadgeDrag();
  }

  function clearBadgeDrag() {
    pressed = null;
    paneFrom.value = '';
    targetId.value = '';
    window.removeEventListener('pointermove', onBadgeMove);
    window.removeEventListener('pointerup', onBadgeUp);
    window.removeEventListener('pointercancel', onBadgeCancel);
  }

  // --- dragging a playlist row ------------------------------------------------
  function onDragOver(ev: DragEvent) {
    if (paneFrom.value) {
      ev.preventDefault();
      return;
    }
    if (!isSplitDrag(ev)) return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
    aim(ev.clientX, ev.clientY, ev.shiftKey);
  }

  function onDragEnter(ev: DragEvent) {
    if (!paneFrom.value && isSplitDrag(ev)) depth.value += 1;
  }

  function onDragLeave() {
    depth.value = Math.max(0, depth.value - 1);
    if (!depth.value) targetId.value = '';
  }

  async function onDrop(ev: DragEvent) {
    depth.value = 0;
    const payload = readSplitDragData(ev);
    if (!payload) return;
    ev.preventDefault();
    aim(ev.clientX, ev.clientY, ev.shiftKey);
    const replaceId = mode.value === 'replace' ? targetId.value : '';
    try {
      const detail = await movieApi.getMovie(payload.mediaId);
      const movie = detail?.movie as MovieItem | undefined;
      if (!movie) throw new Error('movie not found');
      if (replaceId) hooks.replace(replaceId, movie, payload.epIdx || 0);
      else hooks.add(movie, payload.epIdx || 0);
    } catch {
      hooks.fail('读取影片信息失败，无法分屏');
    } finally {
      targetId.value = '';
    }
  }

  return {
    depth,
    targetId,
    mode,
    paneFrom,
    visible,
    targetRect,
    badgePointerDown,
    onDragOver,
    onDragEnter,
    onDragLeave,
    onDrop,
  };
}
