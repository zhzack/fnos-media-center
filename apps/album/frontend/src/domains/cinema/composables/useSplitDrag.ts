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
