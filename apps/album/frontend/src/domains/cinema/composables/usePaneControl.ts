import { computed, inject, onBeforeUnmount, onMounted, shallowReactive, type InjectionKey, type Ref } from 'vue';

/** A pane's playback handle. Every video that joins a split registers one, so
 *  the host can pause or resume the whole wall with a single switch. */
export interface PaneControl {
  play(): void;
  pause(): void;
  /** Drives the switch's label: "play all" only when every pane is paused. */
  paused: Ref<boolean>;
  /** Sound belongs to the pane, not to the wall: several films may talk at
   *  once, so the host reports how many are live instead of nominating one. */
  muted: Ref<boolean>;
}

/** Provided by the split host so the page's own player can join the switch
 *  without the page needing to know which slot it occupies. */
export interface SplitPaneBus {
  register(ctl: PaneControl): void;
  unregister(): void;
}

export const SPLIT_PANE_BUS: InjectionKey<SplitPaneBus> = Symbol('split-pane-bus');

/** Provided by the split host: true while the page's own player is one pane of
 *  a wall. The player then turns its control bar into an overlay that fades out
 *  after idle — a docked bar in every pane would eat the whole video area. */
export const SPLIT_CHROME: InjectionKey<Readonly<Ref<boolean>>> = Symbol('split-chrome');

const paneCtl = shallowReactive<Record<string, PaneControl>>({});
const paneList = computed(() => Object.values(paneCtl));

/** True when every pane that reported in is paused. Panes still preparing
 *  their stream have not fired `play` yet, so they count as paused. */
export const allPaused = computed(
  () => paneList.value.length > 0 && paneList.value.every((c) => c.paused.value)
);

export function registerPaneControl(id: string, ctl: PaneControl) {
  paneCtl[id] = ctl;
}

/** Slots that are actually making sound right now. A set, not an owner:
 *  muting one pane leaves the others exactly as their viewers left them. */
export const audibleIds = computed(() =>
  Object.entries(paneCtl)
    .filter(([, c]) => !c.muted.value)
    .map(([id]) => id)
);

export function unregisterPaneControl(id: string) {
  delete paneCtl[id];
}

export function setAllPaused(paused: boolean) {
  for (const c of paneList.value) {
    if (paused) c.pause();
    else c.play();
  }
}

/**
 * Wire a plain `<video>` into the wall switch. Passing `id` registers a split
 * pane; leaving it out registers through the host's bus, which is how the
 * page's main player (rendered in a slot) joins without knowing its id.
 */
export function usePaneControl(opts: {
  video: Ref<HTMLVideoElement | null>;
  playing: Ref<boolean>;
  muted: Ref<boolean>;
  id?: string;
}) {
  const bus = inject(SPLIT_PANE_BUS, null);
  const ctl: PaneControl = {
    play: () => void opts.video.value?.play().catch(() => {}),
    pause: () => opts.video.value?.pause(),
    paused: computed(() => !opts.playing.value),
    muted: opts.muted,
  };
  onMounted(() => {
    if (opts.id) registerPaneControl(opts.id, ctl);
    else bus?.register(ctl);
  });
  onBeforeUnmount(() => {
    if (opts.id) unregisterPaneControl(opts.id);
    else bus?.unregister();
  });
}
