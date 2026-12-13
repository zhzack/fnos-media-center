/**
 * Drag payload shared by the playlist rows and the split host. Kept in its own
 * module because an SFC cannot export a constant from `<script setup>`.
 */
export const SPLIT_DND_MIME = 'application/x-sa-split';

export interface SplitDragPayload {
  /** Catalog id of the film to open in a new pane. */
  mediaId: number;
  /** Episode index inside that film. */
  epIdx: number;
}

export function setSplitDragData(ev: DragEvent, payload: SplitDragPayload): void {
  if (!ev.dataTransfer) return;
  ev.dataTransfer.effectAllowed = 'copy';
  ev.dataTransfer.setData(SPLIT_DND_MIME, JSON.stringify(payload));
  // Plain text keeps the drag legible when it is dropped outside the app.
  ev.dataTransfer.setData('text/plain', String(payload.mediaId));
}

export function readSplitDragData(ev: DragEvent): SplitDragPayload | null {
  const raw = ev.dataTransfer?.getData(SPLIT_DND_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as SplitDragPayload;
    const mediaId = Number(parsed?.mediaId);
    if (!Number.isInteger(mediaId) || mediaId <= 0) return null;
    return { mediaId, epIdx: Number(parsed?.epIdx) || 0 };
  } catch {
    return null;
  }
}

/**
 * Whether a drag carries a playlist row. Some browsers (Firefox in particular)
 * hide custom MIME types until drop, so the plain-text marker we always set is
 * checked too — otherwise `dragover` would never call `preventDefault` and the
 * drop would be refused before our payload can even be read.
 */
export function isSplitDrag(ev: DragEvent): boolean {
  const types = Array.from(ev.dataTransfer?.types || []);
  return types.includes(SPLIT_DND_MIME) || types.includes('text/plain');
}
