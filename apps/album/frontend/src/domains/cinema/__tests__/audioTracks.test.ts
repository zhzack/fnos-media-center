import { describe, expect, it } from 'vitest';
import { buildAudioTrackOptions, formatAudioTrackLabel } from '../../../components/player/audioTracks';

describe('audioTracks helper', () => {
  it('formats human-readable language, title, codec, and channel layout', () => {
    expect(
      formatAudioTrackLabel({ title: 'Eng', language: 'eng', codec: 'AC3', channels: 6, channel_layout: '5.1(side)' }, 0)
    ).toBe('英语 · AC3 · 5.1');
    expect(
      formatAudioTrackLabel({ title: '国语配音', language: 'chi', codec: 'aac', channels: 2 }, 1)
    ).toBe('国语配音 (中文) · AAC · 2.0');
    expect(
      formatAudioTrackLabel({ language: 'jpn', codec: 'truehd', channels: 8 }, 0)
    ).toBe('日语 · TRUEHD · 7.1');
  });

  it('builds real audio track options with exact active selection', () => {
    const opts = buildAudioTrackOptions(
      [
        { language: 'jpn', codec: 'AC3', channels: 6 },
        { language: 'chi', codec: 'AAC', channels: 2 },
      ],
      1
    );
    expect(opts).toEqual([
      { index: 0, label: '日语 · AC3 · 5.1', enabled: false },
      { index: 1, label: '中文 · AAC · 2.0', enabled: true },
    ]);
    expect(buildAudioTrackOptions([], 0)).toEqual([]);
  });
});
