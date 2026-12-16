export type AspectMode = 'default' | '16:9' | '4:3' | 'stretch';

export const DEFAULT_STAGE_ASPECT = 16 / 9;
export const MIN_STAGE_ASPECT = 0.5;
export const MAX_STAGE_ASPECT = 2.75;

/**
 * Resolve the effective stage aspect ratio (`width / height`) so the player
 * window matches the video's true proportions (2.39:1 cinema, 16:9, 4:3, 9:16)
 * without extreme distortion or layout collapse.
 */
export function resolveStageAspect(params: {
  videoWidth?: number;
  videoHeight?: number;
  hintAspect?: number;
  aspectMode?: AspectMode;
  rotationDeg?: number;
}): number {
  const { videoWidth = 0, videoHeight = 0, hintAspect = 0, aspectMode = 'default', rotationDeg = 0 } = params;
  if (aspectMode === '16:9') return 16 / 9;
  if (aspectMode === '4:3') return 4 / 3;
  let raw = 0;
  if (videoWidth > 0 && videoHeight > 0) {
    raw = videoWidth / videoHeight;
  } else if (Number.isFinite(hintAspect) && hintAspect > 0) {
    raw = hintAspect;
  }
  if (!(raw > 0)) return DEFAULT_STAGE_ASPECT;
  const quarterTurns = Math.abs(Math.round(rotationDeg / 90)) % 2;
  const oriented = quarterTurns === 1 ? 1 / raw : raw;
  return Math.min(MAX_STAGE_ASPECT, Math.max(MIN_STAGE_ASPECT, oriented));
}
