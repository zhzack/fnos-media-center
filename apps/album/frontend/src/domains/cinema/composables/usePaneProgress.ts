import { onBeforeUnmount, onMounted } from 'vue';
import { movieApi } from '../../../api/movieApi';

/**
 * Watch-progress reporter for one wall pane. Unlike the main player it is fed
 * values from `ProVideoPlayer`'s events instead of owning the `<video>`, because
 * the pane hands playback to that component.
 */
export function usePaneProgress(opts: {
  movieId: () => number;
  videoPath: () => string;
  position: () => number;
  duration: () => number;
}) {
  let lastSaved = 0;
  let timer: ReturnType<typeof setInterval> | null = null;

  async function save() {
    const path = opts.videoPath();
    const movieId = opts.movieId();
    const position = opts.position();
    if (!path || !movieId || position <= 0) return;
    lastSaved = position;
    const duration = opts.duration();
    try {
      await movieApi.saveWatchProgress(movieId, {
        video_path: path,
        position_sec: Math.floor(position),
        duration_sec: Math.floor(duration),
        completed: Boolean(duration && duration - position < 10),
      });
    } catch {
      /* progress is best-effort */
    }
  }

  /** Called on `timeupdate`: throttle to one write per 15s of playback. */
  function maybeSave(currentSec: number) {
    if (currentSec - lastSaved > 15) void save();
  }

  onMounted(() => {
    timer = setInterval(() => void save(), 30_000);
  });

  onBeforeUnmount(() => {
    if (timer) clearInterval(timer);
    void save();
  });

  return { save, maybeSave };
}
