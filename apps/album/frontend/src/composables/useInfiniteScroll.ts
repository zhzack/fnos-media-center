import { onMounted, onUnmounted, watch, type Ref } from 'vue';

/**
 * Automatically trigger `onLoadMore` when `sentinel` scrolls into viewport.
 */
export function useInfiniteScroll(
  sentinel: Ref<HTMLElement | null>,
  canLoadMore: () => boolean,
  onLoadMore: () => void | Promise<void>
) {
  let observer: IntersectionObserver | null = null;

  function attach() {
    if (observer) observer.disconnect();
    if (!sentinel.value) return;
    observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && canLoadMore()) {
          onLoadMore();
        }
      },
      { root: null, rootMargin: '480px 0px', threshold: 0.01 }
    );
    observer.observe(sentinel.value);
  }

  onMounted(() => attach());
  watch(sentinel, () => attach());
  onUnmounted(() => {
    if (observer) observer.disconnect();
  });
}
