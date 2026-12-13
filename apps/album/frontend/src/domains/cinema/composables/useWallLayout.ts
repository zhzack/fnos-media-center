/**
 * Recursive split tree for the player's multi-view layout (the way VS Code
 * splits an editor group). A leaf owns one video, a split divides its box
 * between two subtrees at any depth, so "one big on the left + three stacked on
 * the right" is just a tree shape, not a special case.
 *
 * Everything here is pure: the renderer only needs the flattened rectangles.
 */

export type SplitDir = 'h' | 'v';

export type LayoutNode =
  | { kind: 'leaf'; slotId: string }
  | { kind: 'split'; dir: SplitDir; ratio: number; a: LayoutNode; b: LayoutNode };

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface LeafRect extends Box {
  slotId: string;
}

export interface SplitBar extends Box {
  /** Stable identity, also the path used to address the node when dragging. */
  key: string;
  dir: SplitDir;
  ratio: number;
  /** The strip a split owns, used to turn pointer pixels into a ratio. */
  area: Box;
}

export type LayoutPreset = 'auto' | 'grid' | 'leftBig' | 'topBig' | 'rows' | 'columns';

/** Never let a drag collapse a pane to nothing. */
const MIN_RATIO = 0.12;
const MAX_RATIO = 0.88;
const DEFAULT_ASPECT = 16 / 9;
/** A "hero" preset must really look like one: the main pane keeps most of the
 *  room even when the maths would happily give more width to the small ones. */
const HERO_RATIO = 0.62;

export function clampRatio(value: number): number {
  if (!Number.isFinite(value)) return 0.5;
  return Math.min(MAX_RATIO, Math.max(MIN_RATIO, value));
}

export function leafIds(node: LayoutNode): string[] {
  return node.kind === 'leaf' ? [node.slotId] : [...leafIds(node.a), ...leafIds(node.b)];
}

export function leafCount(node: LayoutNode): number {
  return node.kind === 'leaf' ? 1 : leafCount(node.a) + leafCount(node.b);
}

/** Split one leaf into two; the other leaves keep their exact position. */
export function splitLeaf(
  node: LayoutNode,
  slotId: string,
  dir: SplitDir,
  newId: string,
  ratio = 0.5
): LayoutNode {
  if (node.kind === 'leaf') {
    if (node.slotId !== slotId) return node;
    return {
      kind: 'split',
      dir,
      ratio: clampRatio(ratio),
      a: { kind: 'leaf', slotId },
      b: { kind: 'leaf', slotId: newId },
    };
  }
  const a = splitLeaf(node.a, slotId, dir, newId, ratio);
  const b = splitLeaf(node.b, slotId, dir, newId, ratio);
  return a === node.a && b === node.b ? node : { ...node, a, b };
}

/** Drop a leaf and let its sibling take over the parent's box (VS Code rule). */
export function removeLeaf(node: LayoutNode, slotId: string): LayoutNode {
  if (node.kind === 'leaf') return node;
  if (node.a.kind === 'leaf' && node.a.slotId === slotId) return node.b;
  if (node.b.kind === 'leaf' && node.b.slotId === slotId) return node.a;
  const a = removeLeaf(node.a, slotId);
  const b = removeLeaf(node.b, slotId);
  return a === node.a && b === node.b ? node : { ...node, a, b };
}

function childPath(path: string, side: 0 | 1): string {
  return `${path}${side}`;
}

export function setBarRatio(node: LayoutNode, key: string, ratio: number, path = 's'): LayoutNode {
  if (node.kind === 'leaf') return node;
  if (path === key) return { ...node, ratio: clampRatio(ratio) };
  const leftPath = childPath(path, 0);
  const rightPath = childPath(path, 1);
  if (key.startsWith(leftPath)) return { ...node, a: setBarRatio(node.a, key, ratio, leftPath) };
  if (key.startsWith(rightPath)) return { ...node, b: setBarRatio(node.b, key, ratio, rightPath) };
  return node;
}

/** Replace one leaf's payload without touching the tree shape (reorder). */
export function swapLeaves(node: LayoutNode, idA: string, idB: string): LayoutNode {
  if (idA === idB || node.kind === 'leaf') return node;
  const leaves = new Set(leafIds(node));
  if (!leaves.has(idA) || !leaves.has(idB)) return node;
  const renamed = (n: LayoutNode): LayoutNode => {
    if (n.kind === 'leaf') {
      if (n.slotId === idA) return { ...n, slotId: idB };
      if (n.slotId === idB) return { ...n, slotId: idA };
      return n;
    }
    return { ...n, a: renamed(n.a), b: renamed(n.b) };
  };
  return renamed(node);
}

/** Flatten to absolutely-positioned panes plus the divider strips. */
export function flatten(root: LayoutNode): { rects: LeafRect[]; bars: SplitBar[] } {
  const rects: LeafRect[] = [];
  const bars: SplitBar[] = [];
  const walk = (node: LayoutNode, x: number, y: number, w: number, h: number, path: string) => {
    if (node.kind === 'leaf') {
      rects.push({ slotId: node.slotId, x, y, w, h });
      return;
    }
    const cut = node.ratio;
    if (node.dir === 'h') {
      bars.push({
        key: path,
        dir: 'h',
        ratio: cut,
        x: x + w * cut,
        y,
        w: 0,
        h,
        area: { x, y, w, h },
      });
      walk(node.a, x, y, w * cut, h, childPath(path, 0));
      walk(node.b, x + w * cut, y, w * (1 - cut), h, childPath(path, 1));
    } else {
      bars.push({
        key: path,
        dir: 'v',
        ratio: cut,
        x,
        y: y + h * cut,
        w,
        h: 0,
        area: { x, y, w, h },
      });
      walk(node.a, x, y, w, h * cut, childPath(path, 0));
      walk(node.b, x, y + h * cut, w, h * (1 - cut), childPath(path, 1));
    }
  };
  walk(root, 0, 0, 1, 1, 's');
  return { rects, bars };
}

/** Share of a pane actually covered by the picture once it is letterboxed in.
 *  `w`/`h` may be fractions of the container, so `containerAspect` folds them
 *  back into a real pixel ratio. */
export function tileFill(w: number, h: number, aspect: number, containerAspect = 1): number {
  if (!(w > 0) || !(h > 0) || !Number.isFinite(aspect) || aspect <= 0) return 0;
  const boxAspect = (w / h) * containerAspect;
  const visible = aspect >= boxAspect ? boxAspect / aspect : aspect / boxAspect;
  return Math.max(0, Math.min(1, visible));
}

/** Area-weighted coverage: a big pane with a lot of black bars still loses to a
 *  smaller pane that is filled, which is exactly the trade-off we want. */
export function scoreLayout(
  root: LayoutNode,
  aspects: Record<string, number>,
  boxAspect = DEFAULT_ASPECT
): number {
  return flatten(root).rects.reduce((sum, r) => {
    const aspect = aspects[r.slotId] || DEFAULT_ASPECT;
    return sum + r.w * r.h * tileFill(r.w, r.h, aspect, boxAspect);
  }, 0);
}

function aspectOf(aspects: Record<string, number>, id: string): number {
  const value = aspects[id];
  return Number.isFinite(value) && value > 0 ? value : DEFAULT_ASPECT;
}

/** How much of a split each side needs. Side by side, width tracks the aspect;
 *  stacked, height tracks its inverse — that is what makes panes fill. */
function ratioFor(
  leftIds: string[],
  rightIds: string[],
  aspects: Record<string, number>,
  dir: SplitDir
): number {
  const need = (ids: string[]) =>
    ids.reduce((sum, id) => sum + (dir === 'h' ? aspectOf(aspects, id) : 1 / aspectOf(aspects, id)), 0);
  const a = need(leftIds);
  const b = need(rightIds);
  if (!(a + b > 0)) return 0.5;
  return clampRatio(a / (a + b));
}

/** Split count in half while following the box aspect, then recurse. This is the
 *  candidate that turns four 16:9 films into a balanced 2x2 with no letterbox. */
function buildBalanced(ids: string[], aspects: Record<string, number>, boxAspect: number): LayoutNode {
  if (ids.length === 1) return { kind: 'leaf', slotId: ids[0] };
  const avgAspect = ids.reduce((sum, id) => sum + aspectOf(aspects, id), 0) / ids.length;
  const dir: SplitDir = boxAspect >= avgAspect ? 'h' : 'v';
  let pivot = 1;
  let bestErr = Infinity;
  for (let k = 1; k < ids.length; k += 1) {
    const r = ratioFor(ids.slice(0, k), ids.slice(k), aspects, dir);
    const err = Math.abs(Math.log(r / (1 - r)));
    if (err < bestErr) {
      bestErr = err;
      pivot = k;
    }
  }
  const ratio = ratioFor(ids.slice(0, pivot), ids.slice(pivot), aspects, dir);
  const childAspect = (r: number) => (dir === 'h' ? boxAspect * r : boxAspect / r);
  return {
    kind: 'split',
    dir,
    ratio,
    a: buildBalanced(ids.slice(0, pivot), aspects, childAspect(ratio)),
    b: buildBalanced(ids.slice(pivot), aspects, childAspect(1 - ratio)),
  };
}

/** First id becomes the hero pane, the rest stack along `dir`. */
function buildHero(ids: string[], aspects: Record<string, number>, dir: SplitDir): LayoutNode {
  if (ids.length === 1) return { kind: 'leaf', slotId: ids[0] };
  const outer: SplitDir = dir === 'v' ? 'h' : 'v';
  let rest: LayoutNode = { kind: 'leaf', slotId: ids[ids.length - 1] };
  for (let i = ids.length - 2; i >= 1; i -= 1) {
    const tail = leafIds(rest);
    rest = {
      kind: 'split',
      dir,
      ratio: ratioFor([ids[i]], tail, aspects, dir),
      a: { kind: 'leaf', slotId: ids[i] },
      b: rest,
    };
  }
  return {
    kind: 'split',
    dir: outer,
    ratio: HERO_RATIO,
    a: { kind: 'leaf', slotId: ids[0] },
    b: rest,
  };
}

/** All panes in a single row (`dir` = 'h') or column (`dir` = 'v'). */
function buildStack(ids: string[], aspects: Record<string, number>, dir: SplitDir): LayoutNode {
  let node: LayoutNode = { kind: 'leaf', slotId: ids[ids.length - 1] };
  for (let i = ids.length - 2; i >= 0; i -= 1) {
    node = {
      kind: 'split',
      dir,
      ratio: ratioFor([ids[i]], leafIds(node), aspects, dir),
      a: { kind: 'leaf', slotId: ids[i] },
      b: node,
    };
  }
  return node;
}

/**
 * Build a layout for the given panes. `auto` scores every candidate and keeps
 * the one that wastes the least screen area, which is why a wall of 16:9 films
 * lands on a 2x2 grid while a wall of phone-shot vertical clips stacks instead.
 */
export function layoutFor(
  preset: LayoutPreset,
  ids: string[],
  aspects: Record<string, number>,
  boxAspect: number
): LayoutNode {
  if (ids.length <= 1) return { kind: 'leaf', slotId: ids[0] ?? 'main' };
  const safeAspect = Number.isFinite(boxAspect) && boxAspect > 0 ? boxAspect : DEFAULT_ASPECT;
  const candidates: LayoutNode[] = [];
  if (preset === 'auto' || preset === 'grid') candidates.push(buildBalanced(ids, aspects, safeAspect));
  if (preset === 'auto' || preset === 'leftBig') candidates.push(buildHero(ids, aspects, 'v'));
  if (preset === 'auto' || preset === 'topBig') candidates.push(buildHero(ids, aspects, 'h'));
  if (preset === 'auto' || preset === 'rows') candidates.push(buildStack(ids, aspects, 'h'));
  if (preset === 'auto' || preset === 'columns') candidates.push(buildStack(ids, aspects, 'v'));
  return candidates.reduce(
    (best, current) =>
      scoreLayout(current, aspects, safeAspect) > scoreLayout(best, aspects, safeAspect) ? current : best,
    candidates[0]
  );
}

/** Which way to cut when the user splits the focused pane by hand. */
export function preferredDir(boxAspect: number, aspect: number): SplitDir {
  const wide = Number.isFinite(boxAspect) && boxAspect > 0 ? boxAspect : DEFAULT_ASPECT;
  return wide >= aspect ? 'h' : 'v';
}
