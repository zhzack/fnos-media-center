import { nextTick, watch, type Ref } from 'vue';
import type MoviePlayerPage from '@/components/movies/MoviePlayerPage.vue';
import type { MovieItem, PlaylistItem } from '@/types';

const CONTROLS_ZONE_PX = 150;
const STAGE_IDLE_MS = 1500;
const RIGHT_EDGE_OPEN_PX = 56;

export interface StageOptions {
  stageFullscreen: Ref<boolean>;
  showPlayerPlaylist: Ref<boolean>;
  playlistPinned: Ref<boolean>;
  isPlaying: Ref<boolean>;
  activeMovie: Ref<MovieItem | null>;
  activeQueuePhoto: Ref<PlaylistItem | null>;
  activeActorPage: Ref<string>;
  playerPageRef: Ref<InstanceType<typeof MoviePlayerPage> | null>;
  showMatchModal: Ref<boolean>;
  showLibModal: Ref<boolean>;
  showPlaylistModal: Ref<boolean>;
  onEscapeShowDetails: () => void | Promise<void>;
  onEscapeCloseMovie: () => void | Promise<void>;
  onEscapeBackActor: () => void;
  onPlayNext: () => void | Promise<void>;
  onPlayPrev: () => void | Promise<void>;
  onTogglePlaylist: () => void;
}

export function usePlayerFullscreenStage(opts: StageOptions) {
  let stageIdleTimer: number | null = null;
  let stageResizeObserver: ResizeObserver | null = null;
  let pointerX = -1;
  let pointerY = -1;
  let pointerInside = false;
  let pointerDown = false;
  let lastFsProbe = 0;

  function getStageEl(): HTMLElement | null {
    return document.getElementById('movie-player-stage');
  }

  function clearStageIdle() {
    if (stageIdleTimer !== null) {
      clearTimeout(stageIdleTimer);
      stageIdleTimer = null;
    }
    getStageEl()?.classList.remove('stage-idle');
  }

  function isImmersiveFullscreen(): boolean {
    const stage = getStageEl();
    if (!stage) return false;
    const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
    if (fullEl && (fullEl === stage || stage.contains(fullEl))) return true;
    if (stage.classList.contains('pvp-web-fullscreen')) return true;
    const box = stage.querySelector('.pvp-root') as HTMLElement | null;
    const rect = box?.getBoundingClientRect();
    return Boolean(rect && rect.width >= window.innerWidth * 0.85 && rect.height >= window.innerHeight * 0.85);
  }

  function stageRect(): DOMRect {
    if (opts.stageFullscreen.value || isImmersiveFullscreen()) {
      return new DOMRect(0, 0, window.innerWidth, window.innerHeight);
    }
    const stage = getStageEl();
    const rect = stage?.getBoundingClientRect();
    if (rect && rect.width > 0 && rect.height > 0) return rect;
    const media = stage?.querySelector('video, .pvp-root') as HTMLElement | null;
    const mrect = media?.getBoundingClientRect();
    return mrect && mrect.width > 0 && mrect.height > 0 ? mrect : new DOMRect(0, 0, 0, 0);
  }

  function pointerInRect(rect: DOMRect, padX = 0, padY = 0): boolean {
    if (!pointerInside) return false;
    return (
      pointerX >= rect.left - padX &&
      pointerX <= rect.right + padX &&
      pointerY >= rect.top - padY &&
      pointerY <= rect.bottom + padY
    );
  }

  function pointerInControlsZone(): boolean {
    const rect = stageRect();
    if (rect.width < 8 || rect.height < 8) return false;
    return pointerY >= rect.bottom - CONTROLS_ZONE_PX && pointerInRect(rect);
  }

  function pointerInPlaylist(): boolean {
    const pane = getStageEl()?.querySelector('.playlist-pane') as HTMLElement | null;
    return pane ? pointerInRect(pane.getBoundingClientRect(), 2, 8) : false;
  }

  function isInteracting(): boolean {
    const stage = getStageEl();
    if (stage?.querySelector('.pvp-settings-panel, .pvp-context-menu')) return true;
    return pointerDown || pointerInControlsZone() || pointerInPlaylist();
  }

  function refreshStageFullscreen() {
    const val = isImmersiveFullscreen();
    if (val !== opts.stageFullscreen.value) opts.stageFullscreen.value = val;
  }

  function markStageActivity() {
    const stage = getStageEl();
    clearStageIdle();
    if (!stage || !(opts.stageFullscreen.value || isImmersiveFullscreen())) return;
    if (isInteracting()) return;
    stageIdleTimer = window.setTimeout(() => {
      stageIdleTimer = null;
      if (!(opts.stageFullscreen.value || isImmersiveFullscreen()) || isInteracting()) return;
      const video = stage.querySelector('video');
      if (video && !video.paused) stage.classList.add('stage-idle');
    }, STAGE_IDLE_MS);
  }

  function onViewportLeave() {
    pointerInside = false;
    pointerDown = false;
    pointerX = -1;
    pointerY = -1;
    const stage = getStageEl();
    if (!stage || !(opts.stageFullscreen.value || isImmersiveFullscreen())) return;
    if (!opts.playlistPinned.value) opts.showPlayerPlaylist.value = false;
    opts.playerPageRef.value?.hideControlsNow?.();
    if (!stage.querySelector('.pvp-settings-panel, .pvp-context-menu')) {
      const video = stage.querySelector('video');
      if (video && !video.paused) stage.classList.add('stage-idle');
    }
  }

  function onWindowMouseOut(ev: MouseEvent) {
    if (!ev.relatedTarget) onViewportLeave();
  }

  function onStagePointerDown(ev: PointerEvent) {
    const stage = getStageEl();
    if (!stage) return;
    lastFsProbe = Date.now();
    refreshStageFullscreen();
    if (!opts.stageFullscreen.value) return;
    const rect = stageRect();
    if (ev.clientX < rect.left || ev.clientX > rect.right || ev.clientY < rect.top || ev.clientY > rect.bottom) return;
    pointerX = ev.clientX;
    pointerY = ev.clientY;
    pointerInside = true;
    pointerDown = true;
    clearStageIdle();
    opts.playerPageRef.value?.pokeControls(true);
  }

  function onStagePointerUp() {
    if (!pointerDown) return;
    pointerDown = false;
    markStageActivity();
    opts.playerPageRef.value?.pokeControls(isInteracting());
  }

  function onPlayerStageMouseMove(ev: MouseEvent) {
    pointerX = ev.clientX;
    pointerY = ev.clientY;
    pointerInside = true;
    const stage = getStageEl();
    if (!stage) return;
    const now = Date.now();
    if (now - lastFsProbe > 200) {
      lastFsProbe = now;
      refreshStageFullscreen();
    }
    markStageActivity();
    opts.playerPageRef.value?.pokeControls(isInteracting());

    const rect = stageRect();
    if (rect.width < 8 || rect.height < 8 || !pointerInRect(rect)) return;
    if (!isImmersiveFullscreen() || opts.playlistPinned.value) return;

    const settingsEl = stage.querySelector('.pvp-settings-panel') as HTMLElement | null;
    if (settingsEl && pointerInRect(settingsEl.getBoundingClientRect(), 8, 8)) return;

    const pane = stage.querySelector('.playlist-pane') as HTMLElement | null;
    if (pane && pointerInRect(pane.getBoundingClientRect(), 2, 8)) {
      opts.showPlayerPlaylist.value = true;
      return;
    }
    if (ev.clientY > rect.bottom - 120) {
      opts.showPlayerPlaylist.value = false;
      return;
    }
    const distance = rect.right - ev.clientX;
    if (distance <= RIGHT_EDGE_OPEN_PX) opts.showPlayerPlaylist.value = true;
    else if (distance >= 210) opts.showPlayerPlaylist.value = false;
  }

  function onFullscreenChange() {
    const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
    refreshStageFullscreen();
    if (fullEl || getStageEl()?.classList.contains('pvp-web-fullscreen')) {
      if (!opts.playlistPinned.value) opts.showPlayerPlaylist.value = false;
    } else {
      clearStageIdle();
      opts.playlistPinned.value = false;
      opts.showPlayerPlaylist.value = true;
    }
  }

  function setupStageObserver() {
    const stage = getStageEl();
    stageResizeObserver?.disconnect();
    stageResizeObserver = null;
    if (!stage) return;
    stageResizeObserver = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width || 0;
      if (width) stage.classList.toggle('stage-narrow', width < 820);
    });
    stageResizeObserver.observe(stage);
  }

  function onPlaylistKeyDown(ev: KeyboardEvent) {
    const target = ev.target as HTMLElement | null;
    if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;

    if (ev.key === 'Escape' && !opts.showMatchModal.value && !opts.showLibModal.value && !opts.showPlaylistModal.value) {
      const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
      if (fullEl || opts.stageFullscreen.value) return;
      if (opts.activeMovie.value && opts.isPlaying.value) {
        ev.preventDefault();
        void opts.onEscapeShowDetails();
        return;
      }
      if (opts.activeMovie.value && !opts.isPlaying.value) {
        ev.preventDefault();
        void opts.onEscapeCloseMovie();
        return;
      }
      if (opts.activeActorPage.value) {
        ev.preventDefault();
        opts.onEscapeBackActor();
        return;
      }
    }

    if (!opts.isPlaying.value || (!opts.activeMovie.value && !opts.activeQueuePhoto.value)) return;
    if (ev.key === 'PageDown' || ev.key === 'n' || ev.key === 'N') {
      ev.preventDefault();
      void opts.onPlayNext();
    } else if (ev.key === 'PageUp' || ev.key === 'b' || ev.key === 'B') {
      ev.preventDefault();
      void opts.onPlayPrev();
    } else if (ev.key === 'p' || ev.key === 'P') {
      ev.preventDefault();
      opts.onTogglePlaylist();
    }
  }

  watch(
    () => opts.isPlaying.value && Boolean(opts.activeMovie.value),
    async (playing) => {
      if (playing) {
        await nextTick();
        setupStageObserver();
      } else {
        stageResizeObserver?.disconnect();
        stageResizeObserver = null;
        clearStageIdle();
      }
    },
  );

  watch(opts.stageFullscreen, (val) => {
    const el = getStageEl();
    if (el) el.classList.toggle('stage-fullscreen-active', val);
    if (!val) clearStageIdle();
  });

  function mountStageListeners() {
    window.addEventListener('keydown', onPlaylistKeyDown);
    document.addEventListener('fullscreenchange', onFullscreenChange);
    document.addEventListener('webkitfullscreenchange', onFullscreenChange);
    window.addEventListener('mousemove', onPlayerStageMouseMove, { capture: true, passive: true });
    window.addEventListener('pointerdown', onStagePointerDown, { capture: true, passive: true });
    window.addEventListener('pointerup', onStagePointerUp, { capture: true, passive: true });
    window.addEventListener('pointercancel', onStagePointerUp, { capture: true, passive: true });
    document.documentElement.addEventListener('mouseleave', onViewportLeave);
    window.addEventListener('mouseout', onWindowMouseOut, { passive: true });
    window.addEventListener('blur', onViewportLeave);
  }

  function unmountStageListeners() {
    window.removeEventListener('keydown', onPlaylistKeyDown);
    document.removeEventListener('fullscreenchange', onFullscreenChange);
    document.removeEventListener('webkitfullscreenchange', onFullscreenChange);
    window.removeEventListener('mousemove', onPlayerStageMouseMove, { capture: true } as any);
    window.removeEventListener('pointerdown', onStagePointerDown, { capture: true } as any);
    window.removeEventListener('pointerup', onStagePointerUp, { capture: true } as any);
    window.removeEventListener('pointercancel', onStagePointerUp, { capture: true } as any);
    document.documentElement.removeEventListener('mouseleave', onViewportLeave);
    window.removeEventListener('mouseout', onWindowMouseOut);
    window.removeEventListener('blur', onViewportLeave);
    pointerInside = false;
    pointerDown = false;
    stageResizeObserver?.disconnect();
    stageResizeObserver = null;
    clearStageIdle();
  }

  return { clearStageIdle, mountStageListeners, unmountStageListeners };
}
