---
name: media-center-architecture
description: >-
  Architecture design, Clean Architecture dependency boundaries, Single Source of Truth (SSOT)
  state-machine governance, TDD refactoring, and giant Vue SFC decomposition playbook for the
  fnOS Media Center (spatial-3d-lab). Use whenever designing new features, refactoring modules,
  splitting large Vue/Python files, diagnosing tangled UI/playback state, or reviewing architecture.
---

# Media Center Architecture & Refactoring Skill

> Synthesizes proven patterns from `obra/superpowers` (plan → baseline → RED-GREEN-REFACTOR),
> `clean-architecture-skills` (Dependency Rule & Ports/Adapters), and `vue-best-practices`
> (Composition API state extraction & strict typing), calibrated to this repository's `AGENTS.md`
> constraints and automated gates.

## 1. Mandatory Pre-Code Contract (Never Refactor Blindly)

Before writing or refactoring non-trivial code, explicitly verify these 4 invariants:

1. **Single Source of Truth (SSOT) Check** — Every cross-component state MUST have exactly ONE owner:
   - **Fullscreen Host**: `#movie-player-stage` only (`usePlayerFullscreenStage.ts`). Child components (`PlayerSplitHost`, `WallPanePlayer`) MUST NEVER call `requestFullscreen()` on inner subtrees or register competing `fullscreenchange` toggles.
   - **Split-Screen Session**: `useVideoWall.ts` in memory only. `localStorage` stores ONLY layout `preset`, NEVER concrete movie `slots` or `tree`. Leaving playback / switching tabs MUST call `resetSessionSplit()`.
   - **Playback Queue & Ordering**: `useCinemaPlayback.ts` (`buildMergedPlayEntries`, `playFromList`). Cards pass context lists; playback owns optimistic queue state & server sync.
   - **Tab Navigation Reset**: `shellStore.ts` (`requestTabReset`) + `AppShell.vue`. Clicking an already-active tab resets sub-views and clears route query.
   - **Database Schema & Ownership**: `spatial_album/migrations.py` (`DOMAIN_TABLES` + `DDL`). Cross-domain reads go through service methods, NEVER raw `SELECT` on another domain's table.
   - **Design Tokens**: `apps/album/frontend/src/design/tokens.css`. Never invent ad-hoc color systems inside component CSS.

2. **Dependency Direction (Clean Architecture)**
   - **Pure Logic Layer** (`packages/media_core/`, `frontend/src/domains/*/composables/*.ts`, `movieUtils.ts`): Pure functions & state machines, zero direct DOM globals (`window.` guarded via `globalThis`) or framework lock-in, 100% unit-testable in `pytest` or `vitest` (Node).
   - **Adapter / Service Layer** (`packages/media_clients/`, `spatial_album/{cinema,bangumi,acquire,library,platform}/`, `frontend/src/api/`): IO, HTTP, SQLite, ffmpeg. Depends inward on core models/contracts.
   - **Presentation / Delivery Layer** (`*.vue`, FastAPI routes): Thin orchestration + declarative rendering. Business rules and complex state transitions MUST NOT accumulate inside `.vue` `<script setup>` blocks.

3. **File-Size & Baseline Ratchet (`scripts/file_size_baseline.json`)**
   - Hard ceilings for new files: **`.py <= 600` lines**, **`.vue <= 500` lines**.
   - Existing legacy giants are strictly **ratchet-only (non-increasing)**. Whenever splitting a giant file, run `python scripts/check_file_size.py --update-baseline` after the split to lock in the lower ceiling permanently.

4. **Test-First State-Machine Guardrail**
   - Whenever fixing a state bug or refactoring a composable/domain service, add or extend a focused **Vitest** (`apps/album/frontend/src/domains/cinema/__tests__/*.test.ts`) or **pytest** (`tests/`) test that reproduces the invariant FIRST before concluding the task.

## 2. Giant Vue SFC Decomposition SOP

When touching a `.vue` file above 500 lines (`MovieDetailPage.vue`, `ProVideoPlayer.vue`, `MovieActorPage.vue`, `HubBangumiPanel.vue`, `MovieCardGrid.vue`):

1. **Extract Pure Helpers First**: Move formatting, URL builders, sorting/grouping, and state-transition policies into `.ts` modules under `src/domains/<domain>/composables/` or `movieUtils.ts` + add Vitest unit tests.
2. **Extract Self-Contained UI Subcomponents**: Slice coherent visual sections (e.g., Hero header, Episode/Season strip, MediaInfo/File specs panel, Modal dialogs) into focused child `.vue` components (`<= 350` lines each) with explicit typed `defineProps` and `defineEmits`.
3. **Avoid Prop-Drilling & Boolean-Prop Sprawl**: Pass grouped semantic objects or use domain composables instead of 15 unrelated boolean props.
4. **Tighten Baseline**: Verify `npm test`, `npm run build`, and `python scripts/check_file_size.py`, then commit structural extraction cleanly.

## 3. Architecture Self-Audit Scorecard (Score >= 8/10 Before Finishing)

- [ ] **SSOT (2 pts)**: No duplicated state owners, no stale `localStorage` session leaks, no competing global listeners.
- [ ] **Boundaries (2 pts)**: `check_module_boundaries.py` & `check_schema_registry.py` pass; pure logic lives in `.ts`/`.py` modules rather than `.vue`/route handlers.
- [ ] **Ratchet (2 pts)**: `check_file_size.py` passes with zero bloat (and baseline tightened after splits).
- [ ] **Verification (2 pts)**: New/modified invariants covered by Vitest (`npm test`) and/or `pytest -q`, plus `npm run build` (`vue-tsc -b`) and `ruff --select F821,F811,F822,F823`.
- [ ] **Deploy Discipline (2 pts)**: No manual version bumps; deploy via `apps/album/scripts/deploy.py` / `scripts/deploy_media_hub.py` / `scripts/deploy_studio3d.py`.
