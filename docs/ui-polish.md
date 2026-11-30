# letsclip local UI polish — 19 November 2026

The installed local dashboard and source UI use a quieter neutral light palette, graphite dark palette, coral actions, consistent spacing and restrained frosted surfaces. The photographic background remains subtle. Existing brand images are placeholders until the owner supplies the replacement logo/favicon.

## Before and after

| Before | After | Why |
| --- | --- | --- |
| Bright image competing with translucent cards | Quiet backdrop and stronger card surfaces | Readable hierarchy |
| Theme hidden in Appearance | Persistent top-bar dark-mode switch | Faster access |
| Crowded sidebar | Shorter rows, scrollable creator area, fixed footer | Access without overlap |
| Oversized activity chart | Bounded chart and balanced overview columns | More useful information visible |
| Inconsistent dark controls | Shared light/dark tokens across library, editor, settings | Consistent contrast |

## Components and motion

Shoelace 2.20.1 switch is bundled locally in `web/letsclip-components.js`. Its MIT license is retained in `web/brand/shoelace-LICENSE.md`. `frontend/package.json` and lockfile provide a repeatable build: run `npm ci` then `npm run build` in `frontend`. The shipped app needs no Node process or CDN at runtime. A native fallback remains if the component cannot load.

Theme changes animate surface/color transitions for 260ms. Dialogs enter over 180ms. Reduced motion suppresses transitions. No repeated chart/list polling animations were added.

## Validation

Local Playwright checks passed: Shoelace loading, light/dark toggle, reload persistence, command-search Escape, opening an existing editor, mobile overflow/sidebar, keyboard switch, system theme and reduced motion. No page JavaScript errors were observed. Source JavaScript syntax and diff-whitespace checks passed. No backend code changed, no recording/render interruption, no Render deployment, no commits or pushes in this update. Existing unrelated AGENTS/context changes were preserved.

## Next improvements, prioritized

1. Rebrand public landing/sign-in/reset pages; these are outside this dashboard pass.
2. Add compact and comfortable library density, sorting and status filters.
3. Show download/transcribe/analyze/render stage progress with retry guidance.
4. Expose original capture resolution versus export resolution.
5. Timeline thumbnail strip, visible selection/playhead and safer unsaved-edit feedback.
6. Replace placeholder logo/favicon when supplied; apply both themes.
7. Measure rendering/transcription separately from UI latency; styling cannot fix CPU/network bottlenecks.
8. Benchmark long sessions and add durable storage/owner provisioning before cloud production.
