import { describe, expect, it } from 'vitest';
import type { MovieMediaInfo } from '@/types';
import { chooseHlsProfile } from '../composables/useHlsPrewarm';

type VideoInfo = NonNullable<MovieMediaInfo['video']>;
type AudioInfo = NonNullable<MovieMediaInfo['audio']>;

interface MediaInfoPatch {
  exists?: boolean;
  container?: string;
  file_size?: number;
  duration_sec?: number;
  video?: Partial<VideoInfo>;
  audio?: Partial<AudioInfo>;
  audio_tracks?: Array<Partial<AudioInfo> & { index?: number }>;
}

const DEFAULT_VIDEO: VideoInfo = {
  codec: 'h264',
  bit_depth: 8,
  profile: 'High',
  pix_fmt: 'yuv420p',
  dynamic_range: 'SDR',
  width: 1920,
  height: 1080,
  resolution: '1080p',
  fps: 24,
  bitrate_kbps: 8000,
};

const DEFAULT_AUDIO: AudioInfo = {
  codec: 'aac',
  needs_remux: false,
  channels: 2,
  channel_layout: 'stereo',
  sample_rate: 48000,
  bitrate_kbps: 192,
  language: 'und',
  title: '',
};

function makeMediaInfo(overrides: MediaInfoPatch = {}): MovieMediaInfo {
  const video: VideoInfo = { ...DEFAULT_VIDEO, ...(overrides.video || {}) };
  const audio: AudioInfo = { ...DEFAULT_AUDIO, ...(overrides.audio || {}) };
  const audioTracks = (overrides.audio_tracks || [{ index: 0, ...audio }]).map((t, i) => ({
    ...DEFAULT_AUDIO,
    index: i,
    ...t,
  }));
  return {
    exists: overrides.exists ?? true,
    container: overrides.container ?? 'MP4',
    file_size: overrides.file_size ?? 1_500_000_000,
    duration_sec: overrides.duration_sec ?? 5400,
    video,
    audio,
    audio_tracks: audioTracks,
  } as MovieMediaInfo;
}

describe('useHlsPrewarm chooseHlsProfile', () => {
  it('returns null (direct play) for standard MP4 H.264 + AAC', () => {
    expect(chooseHlsProfile(makeMediaInfo(), 'auto', true)).toBeNull();
  });

  it('returns null for missing or unfinished 0-byte placeholder files', () => {
    expect(chooseHlsProfile(null, 'auto', true)).toBeNull();
    expect(chooseHlsProfile(makeMediaInfo({ exists: false }), 'auto', true)).toBeNull();
    expect(chooseHlsProfile(makeMediaInfo({ duration_sec: 0, file_size: 0 }), 'auto', true)).toBeNull();
  });

  it('uses passthrough for MKV HEVC 8-bit or audio tracks needing remux', () => {
    const mkvHevc8 = makeMediaInfo({
      container: 'MKV',
      video: { codec: 'hevc', bit_depth: 8, profile: 'Main', pix_fmt: 'yuv420p', dynamic_range: 'SDR' },
    });
    expect(chooseHlsProfile(mkvHevc8, 'auto', true)).toBe('passthrough');

    const mp4Dts = makeMediaInfo({
      audio: { codec: 'dts', needs_remux: true },
      audio_tracks: [{ index: 0, codec: 'dts', needs_remux: true }],
    });
    expect(chooseHlsProfile(mp4Dts, 'auto', true)).toBe('passthrough');
  });

  it('transcodes unsafe formats (MKV HEVC 10-bit, Dolby Vision, non-native HEVC 10-bit, MPEG2)', () => {
    const mkvHevc10 = makeMediaInfo({
      container: 'MKV',
      video: { codec: 'hevc', bit_depth: 10, profile: 'Main 10', pix_fmt: 'yuv420p10le', dynamic_range: 'HDR10' },
    });
    expect(chooseHlsProfile(mkvHevc10, 'auto', true)).toBe('transcode');

    const mp4Hevc10 = makeMediaInfo({
      container: 'MP4',
      video: { codec: 'hevc', bit_depth: 10, profile: 'Main 10', pix_fmt: 'yuv420p10le', dynamic_range: 'HDR10' },
    });
    expect(chooseHlsProfile(mp4Hevc10, 'auto', false)).toBe('transcode');
    expect(chooseHlsProfile(mp4Hevc10, 'auto', true)).toBeNull();

    const dv = makeMediaInfo({
      video: { codec: 'hevc', bit_depth: 10, profile: 'Main 10', pix_fmt: 'yuv420p10le', dynamic_range: 'Dolby Vision' },
    });
    expect(chooseHlsProfile(dv, 'auto', true)).toBe('transcode');
  });

  it('honors explicit decode preferences (compatible vs passthrough)', () => {
    const mp4Hevc8 = makeMediaInfo({
      container: 'MP4',
      video: { codec: 'hevc', bit_depth: 8, profile: 'Main', pix_fmt: 'yuv420p', dynamic_range: 'SDR' },
    });
    expect(chooseHlsProfile(mp4Hevc8, 'compatible', true)).toBe('transcode');
    expect(chooseHlsProfile(mp4Hevc8, 'passthrough', true)).toBeNull();

    const mkvHevc10 = makeMediaInfo({
      container: 'MKV',
      video: { codec: 'hevc', bit_depth: 10, profile: 'Main 10', pix_fmt: 'yuv420p10le', dynamic_range: 'HDR10' },
    });
    expect(chooseHlsProfile(mkvHevc10, 'passthrough', false)).toBe('passthrough');
  });
});
