import { ref } from 'vue';

/**
 * Drag & drop reordering for the wall grid. The panel only needs the current
 * slot count and a `move` callback, so the drag bookkeeping lives here instead
 * of bloating the view component.
 */
export function useWallReorder(opts: {
  count: () => number;
  move: (from: number, to: number) => void;
}) {
  const dragFrom = ref(-1);
  const dropTo = ref(-1);
  let lastDragEndAt = 0;

  function onDragStart(ev: DragEvent, idx: number) {
    dragFrom.value = idx;
    if (ev.dataTransfer) {
      ev.dataTransfer.effectAllowed = 'move';
      ev.dataTransfer.setData('text/plain', String(idx));
    }
  }

  function onDragOver(idx: number) {
    if (dragFrom.value < 0) return;
    dropTo.value = idx;
  }

  function onDragLeave(idx: number) {
    if (dropTo.value === idx) dropTo.value = -1;
  }

  function onDrop(idx: number) {
    if (dragFrom.value >= 0) opts.move(dragFrom.value, idx);
    dragFrom.value = -1;
    dropTo.value = -1;
  }

  function onDragEnd() {
    dragFrom.value = -1;
    dropTo.value = -1;
    lastDragEndAt = Date.now();
  }

  /** Touch fallback: HTML5 drag never fires on touch screens, so a tap on the
   *  grip moves that tile one position forward. Mouse users keep dragging, so a
   *  stray click on the grip never reorders the wall by accident. */
  function nudgeSlot(idx: number) {
    if (Date.now() - lastDragEndAt < 250) return; // the click that follows a drag
    if (!window.matchMedia('(pointer: coarse)').matches) return;
    if (opts.count() > 1) opts.move(idx, (idx + 1) % opts.count());
  }

  return { dragFrom, dropTo, onDragStart, onDragOver, onDragLeave, onDrop, onDragEnd, nudgeSlot };
}
