# e2e (sweng template)

Browser tests: every page in Chromium + WebKit, phone (390px) + desktop (1280px), light + dark.
Each page: no sideways scroll, axe accessibility scan, 44px tap targets on phone, a screenshot in
`~/sweng/reports/<project>/screens/` (look at them), and a comparison with approved baselines.

- First time: `npm ci && npx playwright install chromium webkit`
- Run: `npx playwright test` (or `../check.sh`, which runs it)
- After an intended UI change: look at the new screenshots, then `npm run update-baselines`
  and commit the `baselines/` folder. Never update baselines without looking.
- The project provides `start-server.sh` (app on `$E2E_PORT`, throwaway DB) and its own
  `*.setup.ts` (seed data) and `*.spec.ts` (pages and flows).

## WebKit (Safari / iPhone engine) on Arch
Playwright's WebKit build needs Ubuntu libraries (ICU 74, libxml2.so.2, libjxl 0.8), so it can't
run natively on Arch. Run it in Playwright's official image (one-time ~2 GB download):
```
./start-server.sh &                                   # app on the host, port 5055
docker run --rm --network host -v "$PWD":/e2e -w /e2e -e E2E_WEBKIT=1 -e E2E_EXTERNAL_SERVER=1 \
  mcr.microsoft.com/playwright:v1.66.1-noble npx playwright test --project='webkit-*' --project=setup
kill %1
```
Until then, check.sh reports WebKit as NOT RUN.
