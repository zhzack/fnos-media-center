import Hls from 'hls.js';
import { computed, nextTick, watch, type Ref } from 'vue';

export function useHlsAttachment(opts: {
  videoRef: Ref<HTMLVideoElement | null>;
  src: Ref<string>;
  streamType: Ref<'mp4' | 'hls' | undefined>;
  autoplay: Ref<boolean>;
  onFatalError: (code: number, detail: string) => void;
}) {
  let hls: Hls | null = null;

  const isHls = computed(() => {
    const u = opts.src.value || '';
    if (!u) return false;
    return opts.streamType.value === 'hls' || /\.m3u8(?:$|\?)/i.test(u);
  });

  const nativeSrc = computed(() => (isHls.value && Hls.isSupported() ? '' : opts.src.value));

  function destroyHls() {
    if (hls) {
      hls.destroy();
      hls = null;
    }
  }

  watch(
    () => [opts.src.value, isHls.value] as const,
    async ([u, useHls]) => {
      destroyHls();
      if (!u || !useHls || !Hls.isSupported()) return;
      await nextTick();
      const video = opts.videoRef.value;
      if (!video) return;
      hls = new Hls({ enableWorker: true, lowLatencyMode: false });
      hls.loadSource(u);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        if (opts.autoplay.value) void video.play().catch(() => {});
      });
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) opts.onFatalError(4, String(data.details || 'HLS error'));
      });
    },
    { immediate: true }
  );

  return { nativeSrc, destroyHls };
}
