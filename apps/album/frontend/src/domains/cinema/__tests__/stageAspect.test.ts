import { describe, expect, it } from 'vitest';
import {
  DEFAULT_STAGE_ASPECT,
  MAX_STAGE_ASPECT,
  MIN_STAGE_ASPECT,
  resolveStageAspect,
} from '../../../components/player/stageAspect';

describe('resolveStageAspect', () => {
  it('matches natural video ratios for cinema 2.39:1, 16:9, 4:3, and portrait 9:16', () => {
    expect(resolveStageAspect({ videoWidth: 3840, videoHeight: 1608 })).toBeCloseTo(2.388, 2);
    expect(resolveStageAspect({ videoWidth: 1920, videoHeight: 1080 })).toBeCloseTo(16 / 9, 3);
    expect(resolveStageAspect({ videoWidth: 1440, videoHeight: 1080 })).toBeCloseTo(4 / 3, 3);
    expect(resolveStageAspect({ videoWidth: 1080, videoHeight: 1920 })).toBeCloseTo(9 / 16, 3);
  });

  it('uses hintAspect before metadata arrives and falls back to 16:9', () => {
    expect(resolveStageAspect({ hintAspect: 2.35 })).toBeCloseTo(2.35, 2);
    expect(resolveStageAspect({})).toBeCloseTo(DEFAULT_STAGE_ASPECT, 3);
  });

  it('respects explicit aspectMode overrides and 90/270 degree rotation', () => {
    expect(resolveStageAspect({ videoWidth: 1080, videoHeight: 1920, aspectMode: '16:9' })).toBeCloseTo(16 / 9, 3);
    expect(resolveStageAspect({ videoWidth: 1920, videoHeight: 1080, aspectMode: '4:3' })).toBeCloseTo(4 / 3, 3);
    expect(resolveStageAspect({ videoWidth: 1920, videoHeight: 1080, rotationDeg: 90 })).toBeCloseTo(9 / 16, 3);
    expect(resolveStageAspect({ videoWidth: 1920, videoHeight: 1080, rotationDeg: 180 })).toBeCloseTo(16 / 9, 3);
  });

  it('clamps extreme ratios to keep layout usable', () => {
    expect(resolveStageAspect({ videoWidth: 100, videoHeight: 1000 })).toBe(MIN_STAGE_ASPECT);
    expect(resolveStageAspect({ videoWidth: 4000, videoHeight: 400 })).toBe(MAX_STAGE_ASPECT);
  });
});
