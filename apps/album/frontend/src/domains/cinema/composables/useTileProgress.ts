import { onBeforeUnmount, onMounted, type Ref } from 'vue';
import { movieApi } from '../../../api/movieApi';

/** Watch-progress reporter for one wall tile: saves every 30s, on pause and on
 *  unmount, so four tiles resuming later each land where they actually were. */
export function useTileProgress(opts: {
  videoRef: Ref<HTMLVideoElement | null>;
  movieId: () => number;
  videoPath: () => string;
}) {
  let lastSaved = 0;
  let timer: ReturnType<typeof setInterval> | null = null;

  async function save() {
    const v = opts.videoRef.value;
    const path = opts.videoPath();
    const movieId = opts.movieId();
    if (!v || !path || !movieId) return;
    lastSaved = v.currentTime || 0;
    try {
      await movieApi.saveWatchProgress(movieId, {
        video_path: path,
        position_sec: Math.floor(v.currentTime || 0),
        duration_sec: Math.floor(v.duration || 0),
        completed: Boolean(v.duration && v.duration - v.currentTime < 10),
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
