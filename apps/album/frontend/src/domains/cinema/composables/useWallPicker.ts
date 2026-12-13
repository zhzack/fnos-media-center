import { computed, ref } from 'vue';
import { movieApi } from '../../../api/movieApi';
import type { MovieItem } from '../../../types';

/**
 * State for the "add a pane" picker: recently watched by default, catalog search
 * on demand. Shared with nothing else — it exists to keep the split host small.
 */
export function useWallPicker(onPick: (movie: MovieItem) => void) {
  const open = ref(false);
  const query = ref('');
  const results = ref<MovieItem[]>([]);
  const recent = ref<MovieItem[]>([]);
  const loading = ref(false);
  const items = computed(() => (query.value.trim() ? results.value : recent.value));

  async function loadRecent() {
    try {
      const res = await movieApi.getMovies({
        library_id: 'all',
        category: '',
        scrape_status: 'all',
        only_watched: 'true',
        sort_by: 'recent',
        offset: '0',
        limit: '12',
      });
      recent.value = (res.movies || []) as MovieItem[];
    } catch {
      recent.value = [];
    }
  }

  async function search() {
    const term = query.value.trim();
    if (!term) return;
    loading.value = true;
    try {
      const res = await movieApi.getMovies({
        library_id: 'all',
        category: '',
        scrape_status: 'all',
        only_watched: 'false',
        sort_by: 'recent',
        query: term,
        offset: '0',
        limit: '24',
      });
      results.value = (res.movies || []) as MovieItem[];
    } catch {
      results.value = [];
    } finally {
      loading.value = false;
    }
  }

  function openPicker() {
    open.value = true;
    if (!recent.value.length) void loadRecent();
  }

  function pick(movie: MovieItem) {
    onPick(movie);
    open.value = false;
  }

  return { open, query, results, recent, loading, items, search, openPicker, pick };
}
