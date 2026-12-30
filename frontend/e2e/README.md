# Browser regression suite (Playwright)

Fixed, repeatable browser regression for the eight CodeSentinel frontend pages.

## What it does

- Serves the **built frontend** from `dist/` with `vite preview` on `127.0.0.1:4173`.
- Routes browser API requests through `page.route` and local fixtures in `e2e/fixtures.ts`
  (`e2e/support/mock-api.ts`). Downloads bypassing browser routing use the separate loopback
  fixture service on port 8767. The installed-wheel suite is a different, live backend test.
- Answer headers include `X-Fixture-Data: true`; every entity is labelled `[FIXTURE]` / `fixture-*`.
  **These are static local samples, not a live API and not real backend results.** No account,
  credentials, production API or backend process is used.
- Covers desktop (1280x900) and mobile (412x915, touch, DPR 2.625) Chromium viewports:
  page smoke + console/page errors, form validation, keyboard selection on Findings, confirm action,
  filters, repair detail (diff, tests, review), report markdown sanitization + download, agent monitor,
  settings validation/save/doctor, error states with retry on all eight pages, landmarks/skip link,
  44px navigation touch targets and horizontal overflow checks.
- `patch.spec.ts` checks an old record without a link and a task-filtered history with a digest-pinned
  download. The fixed download differs from the preview on purpose. Check the filename, exact
  bytes and layout at 320, 360, 390, 768 and 1440 px. Only the installed-wheel suite compares
  a real CLI export and a live browser download against the same synthetic repair.

## Run

```bash
# from frontend/
npm run build
npm run typecheck
npx --no-install playwright install chromium-headless-shell
npm run test:e2e
```

Useful variants:

```bash
npm run test:e2e:list        # list tests without launching a browser
npm run playwright:check     # inspect the installed headless shell + missing shared libraries
npx playwright test --project=mobile-chromium
```

## Receipt privacy

`npm test` runs the receipt-directory tests before Vitest. The separate
[installed-wheel test](../../docs/RELEASE_CHECKLIST.md) creates an owner-only output directory.
Pass a new directory name under an existing trusted parent outside this repository. It contains
raw screenshots, a report, the test patch and a run-specific JSON summary. Do not share the
folder, even on success. Review images using the [publication guide](../../CONTRIBUTING.md)
before adding them to the approved set. The browser fixture suite above does not generate
publishable evidence of a live backend.

## Linux browser dependencies

Installing system libraries may require an administrator. On a minimal Linux host the
Chromium headless shell may fail to start because shared libraries such as `libnspr4.so`,
`libnss3.so`, `libgbm.so.1`, `libxkbcommon.so.0`, `libatk-1.0.so.0`, `libasound.so.2` are missing.
`npm run playwright:check` lists missing library names without printing the browser installation path. With root available run
`npx playwright install-deps chromium` (or install equivalent distro packages), then rerun
`npm run test:e2e`. Without those libraries the suite cannot execute in a browser on that host;
`npm run test:e2e:list` still verifies test discovery.
