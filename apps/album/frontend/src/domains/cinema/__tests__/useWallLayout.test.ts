import { describe, expect, it } from 'vitest';
import {
  clampRatio,
  flatten,
  layoutFor,
  leafCount,
  leafIds,
  preferredDir,
  removeLeaf,
  scoreLayout,
  setBarRatio,
  splitLeaf,
  swapLeaves,
  tileFill,
  type LayoutNode,
} from '../composables/useWallLayout';

describe('useWallLayout recursive split tree', () => {
  it('flattens a split tree into non-overlapping rects covering full 1x1 area', () => {
    const root = layoutFor('grid', ['a', 'b', 'c', 'd'], { a: 16 / 9, b: 16 / 9, c: 16 / 9, d: 16 / 9 }, 16 / 9);
    const { rects, bars } = flatten(root);

    expect(rects).toHaveLength(4);
    expect(bars).toHaveLength(3);
    const totalArea = rects.reduce((sum, r) => sum + r.w * r.h, 0);
    expect(totalArea).toBeCloseTo(1, 6);
    // 4x 16:9 videos inside a 16:9 box should achieve near-perfect fill (~1.0)
    expect(scoreLayout(root, { a: 16 / 9, b: 16 / 9, c: 16 / 9, d: 16 / 9 }, 16 / 9)).toBeCloseTo(1, 3);
  });

  it('auto-picks horizontal row stacking for vertical 9:16 clips on a wide screen', () => {
    const aspects = { v1: 9 / 16, v2: 9 / 16, v3: 9 / 16 };
    const autoNode = layoutFor('auto', ['v1', 'v2', 'v3'], aspects, 16 / 9);
    const colsNode = layoutFor('columns', ['v1', 'v2', 'v3'], aspects, 16 / 9);

    expect(scoreLayout(autoNode, aspects, 16 / 9)).toBeGreaterThan(scoreLayout(colsNode, aspects, 16 / 9));
    // Auto should place vertical clips side-by-side so each gets full height (h === 1)
    const { rects } = flatten(autoNode);
    expect(rects.every((r) => r.h > 0.99)).toBe(true);
  });

  it('splits, swaps, adjusts bar ratio with clamping, and promotes sibling on remove', () => {
    let tree: LayoutNode = { kind: 'leaf', slotId: 'main' };
    tree = splitLeaf(tree, 'main', 'h', 'p2', 0.5);
    tree = splitLeaf(tree, 'p2', 'v', 'p3', 0.5);

    expect(leafCount(tree)).toBe(3);
    expect(leafIds(tree)).toEqual(['main', 'p2', 'p3']);

    // Swap two leaves without changing geometry
    const swapped = swapLeaves(tree, 'main', 'p3');
    expect(leafIds(swapped)).toEqual(['p3', 'p2', 'main']);

    // Clamp extreme ratio drags to [0.12, 0.88]
    const clamped = setBarRatio(swapped, 's', 0.99);
    expect(flatten(clamped).bars.find((b) => b.key === 's')?.ratio).toBe(0.88);
    expect(clampRatio(NaN)).toBe(0.5);

    // Removing p2 promotes its sibling ('main') into the right half
    const afterRemove = removeLeaf(clamped, 'p2');
    expect(leafIds(afterRemove)).toEqual(['p3', 'main']);
    expect(flatten(afterRemove).bars).toHaveLength(1);
  });

  it('computes tileFill and preferredDir accurately', () => {
    expect(tileFill(0.5, 0.5, 16 / 9, 16 / 9)).toBeCloseTo(1, 6);
    expect(tileFill(0, 0.5, 16 / 9, 16 / 9)).toBe(0);
    expect(preferredDir(16 / 9, 9 / 16)).toBe('h');
    expect(preferredDir(9 / 16, 16 / 9)).toBe('v');
  });
});
