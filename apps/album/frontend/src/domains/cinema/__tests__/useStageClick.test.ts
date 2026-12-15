import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createStageClickController } from '@/domains/cinema/composables/useStageClick';

describe('createStageClickController (single-click pause vs double-click fullscreen)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(10_000);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('toggles play/pause on a clean single click after delay', () => {
    let playing = true;
    let dblCount = 0;
    const ctl = createStageClickController({
      onSingleClick: () => {
        playing = !playing;
      },
      onRollbackSingleClick: () => {
        playing = !playing;
      },
      onDoubleClick: () => {
        dblCount += 1;
      },
    });

    ctl.onClick({ detail: 1 });
    expect(playing).toBe(true);
    vi.advanceTimersByTime(260);
    expect(playing).toBe(false);
    expect(dblCount).toBe(0);
  });

  it('fast double-click (<260ms) toggles fullscreen without pausing playback', () => {
    let playing = true;
    let singleCount = 0;
    let rollbackCount = 0;
    let dblCount = 0;
    const ctl = createStageClickController({
      onSingleClick: () => {
        singleCount += 1;
        playing = !playing;
      },
      onRollbackSingleClick: () => {
        rollbackCount += 1;
        playing = !playing;
      },
      onDoubleClick: () => {
        dblCount += 1;
      },
    });

    ctl.onClick({ detail: 1 });
    vi.advanceTimersByTime(150);
    ctl.onClick({ detail: 2 });
    ctl.onDblClick();
    vi.advanceTimersByTime(500);

    expect(playing).toBe(true);
    expect(singleCount).toBe(0);
    expect(rollbackCount).toBe(0);
    expect(dblCount).toBe(1);
  });

  it('slow double-click (320ms, within Windows 500ms threshold) rolls back accidental pause so video stays playing', () => {
    let playing = true;
    let rollbackCount = 0;
    let dblCount = 0;
    const ctl = createStageClickController({
      onSingleClick: () => {
        playing = !playing;
      },
      onRollbackSingleClick: () => {
        rollbackCount += 1;
        playing = !playing;
      },
      onDoubleClick: () => {
        dblCount += 1;
      },
    });

    // Click #1 fires at t=0; single-click timer fires at t=260ms (briefly pausing)
    ctl.onClick({ detail: 1 });
    vi.advanceTimersByTime(260);
    expect(playing).toBe(false);

    // Click #2 + dblclick arrive at t=320ms: must roll back the accidental pause!
    vi.advanceTimersByTime(60);
    ctl.onClick({ detail: 2 });
    ctl.onDblClick();
    vi.advanceTimersByTime(500);

    expect(playing).toBe(true);
    expect(rollbackCount).toBe(1);
    expect(dblCount).toBe(1);
  });

  it('dismissing an open overlay consumes click without pausing playback', () => {
    let overlayOpen = true;
    let singleCount = 0;
    const ctl = createStageClickController({
      dismissOverlay: () => {
        if (!overlayOpen) return false;
        overlayOpen = false;
        return true;
      },
      onSingleClick: () => {
        singleCount += 1;
      },
      onRollbackSingleClick: () => {},
      onDoubleClick: () => {},
    });

    ctl.onClick({ detail: 1 });
    vi.advanceTimersByTime(400);
    expect(overlayOpen).toBe(false);
    expect(singleCount).toBe(0);
  });
});
