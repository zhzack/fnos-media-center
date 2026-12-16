import { describe, expect, it } from 'vitest';
import { getActiveVttCues, parseVttCues } from '../../../components/player/vttCueEngine';

const SAMPLE_VTT = `\uFEFFWEBVTT

NOTE header comment

1
00:00:51.469 --> 00:00:54.764 align:center
<i>It's the greatest show time!</i>

2
00:11:40.000 --> 00:11:43.500
{\\an8}第一行中文字幕
Second line English &amp; more
`;

describe('vttCueEngine', () => {
  it('parses WebVTT with BOM, NOTE blocks, cue settings, and strips markup cleanly', () => {
    const cues = parseVttCues(SAMPLE_VTT);
    expect(cues).toHaveLength(2);
    expect(cues[0]).toEqual({
      start: 51.469,
      end: 54.764,
      lines: ["It's the greatest show time!"],
    });
    expect(cues[1]).toEqual({
      start: 700,
      end: 703.5,
      lines: ['第一行中文字幕', 'Second line English & more'],
    });
  });

  it('matches cues against logical media time across remux seek offsets and subtitle delay', () => {
    const cues = parseVttCues(SAMPLE_VTT);
    // Simulates remux seek start=699 + video.currentTime=2 => logical time 701s
    expect(getActiveVttCues(cues, 701, 0)).toEqual(['第一行中文字幕', 'Second line English & more']);
    // Positive offset delays subtitles by +2s (700..703.5 becomes 702..705.5)
    expect(getActiveVttCues(cues, 701, 2)).toEqual([]);
    expect(getActiveVttCues(cues, 702.5, 2)).toEqual(['第一行中文字幕', 'Second line English & more']);
    // Negative offset brings subtitles earlier by -2s (700..703.5 becomes 698..701.5)
    expect(getActiveVttCues(cues, 699, -2)).toEqual(['第一行中文字幕', 'Second line English & more']);
  });
});
