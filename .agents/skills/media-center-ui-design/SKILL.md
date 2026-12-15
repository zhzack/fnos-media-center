---
name: media-center-ui-design
description: >-
  UI/UX design system, design-token enforcement, dark/light theme parity, media-card ergonomics,
  and anti-generic visual polish playbook for the fnOS Media Center frontend (Vue 3 + TS).
  Use whenever designing, building, polishing, or auditing Vue components, layouts, CSS,
  cinema/album/bangumi pages, or player chrome.
---

# Media Center UI Design & Polish Skill

> Synthesizes `pbakaus/impeccable` (`DESIGN.md` contract + Operate-mode discipline + anti-slop audit),
> `nextlevelbuilder/ui-ux-pro-max-skill` (priority-tiered UX/a11y/CLS matrix), and
> `vercel-labs/agent-skills` (`web-design-guidelines`), anchored to this repository's
> `docs/DESIGN.md` and `apps/album/frontend/src/design/tokens.css`.

## 1. Mandatory Reference Before Touching UI

Read `docs/DESIGN.md` and `apps/album/frontend/src/design/tokens.css` before modifying styles or adding new UI surfaces.

## 2. Priority-Tiered Design Rules (P1 → P4)

### P1 · Token Discipline & Dual-Theme Parity (Hard Gate)
- **Zero Ad-Hoc Hex Colors**: Use semantic tokens from `tokens.css` (`--bg-app`, `--bg-surface`, `--bg-raised`, `--bg-sunken`, `--fg-default`, `--fg-muted`, `--border-subtle`, `--brand`, `--brand-surface`, `--warning`, `--success`, `--danger`, `--domain-*`).
- **Exception Boundary**: Pure cinema backdrop overlays (dark vignette over posters, `#000` video letterbox stage, or translucent white-on-photo badges like `rgba(15, 23, 42, 0.78)` with `#fff` text) are allowed ONLY inside media-stage/poster overlay classes—never on normal page surfaces, text, or cards where `[data-theme="light"]` must remain crisp and legible.
- **No Inline Style Sprawl**: Avoid `style="background: rgba(...); color: ..."` in templates. Express visual variants with semantic CSS classes (e.g., `.tag-rating`, `.tag-liked`, `.tag-watched`, `.tag-user-score`, `.tag-warn`).
- Run `python scripts/check_ui_tokens.py` after every frontend change to verify no regression in hardcoded hex/inline color count.

### P2 · Layout Architecture, Information Hierarchy & User-Flow Laws
- **Single-Sidebar Canvas Law**: Global navigation lives in `AppSidebar` only. NEVER stack a second permanent vertical sidebar inside sub-pages (`MoviesWallView`, `MediaHubView`, etc.); express sub-views via compact top horizontal pill strips + library dropdowns so media grids retain `>= 75%` horizontal canvas width and degrade cleanly on mobile.
- **Watch Mode vs Admin Mode Separation**:
  - Primary rows/action bars expose ONLY high-frequency user actions (browse, filter, play, like, watched, rate, queue, external player).
  - Low-frequency maintenance actions (rescan, batch scrape, poster/metadata backfill, JAV organize, merge, clean filenames, delete, engine config) MUST be grouped into a single labeled dropdown (`⚙ 库管理 ▾` / `⚙ 影片管理 ▾` / `🧰 运维工具箱 ▾`), keeping top-level primary navigation `<= 4–5` entries.
- **Shortest-Path Unified Search Flow**: Topbar `⌘K` search (`AppTopbar.vue`) MUST resolve local movies (direct play + detail links), matching actors (actor page), AND one-click jump to Hub online search (`#/hub?tab=search&q=...`) from any route.
- **Minimal Chrome Above Playback**: Avoid stacking redundant control rows above/below the video stage; collapse duplicate return buttons and keep topbars slim so the video dominates the first viewport.

### P3 · Media Center Interaction Ergonomics
- **Native Link Semantics (`<a>`) on Every Media Card**:
  - Cover/poster `<a :href="moviePlayHref(id)">`: unmodified left-click starts inline playback (with context list queued); middle-click / Ctrl+click / right-click "Open in new tab" plays directly in a new tab.
  - Title/footer `<a :href="movieDetailHref(id)">`: left-click opens detail view without autoplay; right-click / middle-click opens detail in a new tab.
  - Always use `isPlainLeftClick(ev)` from `movieUtils.ts` so browser modifiers are never hijacked.
- **Player Immersion**:
  - Fullscreen idle (`stage-idle`) MUST hide cursor, floating split toolbars, and control bars cleanly (`opacity: 0; pointer-events: none`).
  - Single-screen playback MUST NOT display multi-pane grid chrome.
- **4 Mandatory UI States**: Every async panel/list/modal must handle **Loading**, **Empty**, **Error**, and **Populated** states clearly with actionable recovery.

### P4 · Visual Hierarchy, Density, CLS & Accessibility
- **Media-First Framing**: Dark-neutral surfaces (`#101214` / `#17191c`) let movie posters, fanart, and photos provide color; never drown media walls in competing neon gradients or excessive border noise.
- **Zero Layout Shift (CLS)**: Media thumbnails/posters MUST declare explicit `aspect-ratio` (`2 / 3` portrait or `16 / 9` landscape) + `object-fit: cover` + `loading="lazy"`.
- **Responsive Breakpoints**: Maintain clean desktop (`>= 1200px`), tablet (`768px–1199px`), and narrow/mobile (`<= 680px`) layouts without horizontal overflow.

### P4 · Accessibility & Micro-Interactions
- Icon-only buttons MUST carry clear `title` / `aria-label` (including keyboard shortcuts where applicable, e.g., `(Esc)`, `(F)`, `(P)`).
- Keep transitions crisp (`--dur-fast: 120ms`, `--dur-base: 200ms`, `--ease`). Never animate layout properties (`width`/`height`/`top`) when `transform`/`opacity` suffices.

## 3. UI Verification Checklist

1. `python scripts/check_ui_tokens.py` (token & inline-style ratchet passes).
2. `cd apps/album/frontend && npm test && npm run build` (Vitest + `vue-tsc` + Vite green).
3. `python scripts/check_file_size.py` (all `.vue` files within baseline).
4. Spot-check both Dark (default) and Light (`[data-theme="light"]`) contrast on modified views.
