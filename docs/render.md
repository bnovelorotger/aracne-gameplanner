# Render deployment and verification

[Open Gameplanner](https://aracne-gameplanner.onrender.com/) to review the product. [Deploy to Render](https://render.com/deploy?repo=https://github.com/bnovelorotger/aracne-gameplanner) is for operators creating a separate instance. An ordinary checkout starts locked without competition data. The hosted instance uses the public summary path from commit 0967de5.

## What the public route serves

The gateway redirects visitors to draft preparation. Browser requests use a same-origin allowlist and rate limits. Next.js and the FastAPI reader bind only to loopback. A verified snapshot enables the public summary mode. A missing runtime secret leaves the default gateway locked. Failed verification stops startup.

The API removes historical draft sequences, game results, evidence indices, row timestamps and game-level evidence. The UI shows counts instead of replays. Pair outcomes require at least two observations. Response tables require at least two comparable games. The original sequence playbook remains private. The simulator still accepts user moves and calls the ranking endpoints. The hosted UI uses initials instead of local artwork. The free instance may sleep after inactivity.

## Build and restore

Operator approval must cover hosting, storage and the exact presentation scope. Keep source data, fitted parameters, URLs and keys out of Git, logs and public artifacts. Stop writers and verify retention, withdrawal and model revisions before each export.

1. In the authorized installation, run `python -m nexus_gateway.snapshot <private-zip> <active-model-root>` outside the target directory. The destination must be outside the checkout. Protect this unencrypted archive. Record its SHA-256 independently.
2. Encrypt the archive using AES-256-GCM with a fresh random 32-byte key and 12-byte nonce. Store the nonce followed by ciphertext and the 16-byte authentication tag. Upload only this encrypted file as an asset of a separate private GitHub release. Compare the uploaded SHA-256 with the local ciphertext and verify anonymous denial.
3. Obtain a fresh signed asset URL from the authenticated GitHub release asset endpoint. In Render Secret Files, configure `aracne-fetch` as JSON with the short-lived HTTPS `url` and ciphertext `sha256`. Configure `aracne-runtime.json` separately with the hex `key` and original archive `sha256`. Never use public build arguments for credentials. Do not mix these with private reviewer grants.
4. Review the exact commit before deploying. A BuildKit secret mount downloads only ciphertext from the GitHub asset host. The private image retains that encrypted package. Rotate SNAPSHOT_REVISION to invalidate the cache for changed data. Refresh the temporary URL before an uncached build. Normal starts reuse the image without a GitHub token or a personal PC.
5. The process authenticates the package and validates the archive, member list, source gate and model bindings. It restores into temporary storage with a read-only database. Only the ephemeral copies receive the local file identity. The runtime never trains a model or requests new GRID data.

On withdrawal, suspend serving immediately, retire the private release and affected images, and revoke the runtime key. Reconcile source data and permissions before redeployment. The hosted snapshot cannot observe subsequent changes on the original PC. Automatic deploys are disabled. Keep access to the Render workspace restricted.

## Checks

From apps/web with Playwright Chromium installed:

```sh
node scripts/check-render.mjs
node scripts/gameplanner.mjs --hosted --direct
```

The first checks anonymous direct entry, viewport width, blocked history and no-store headers. The second runs a real FlyQuest vs Cloud9 Kia rehearsal, checks for aggregate responses and verifies B12, Standard, Fearless, risk leaders, strategic cost and game-two locks. Use synthetic fixtures for automated regression tests.

Local verification on 2027-01-02 passed 78 Python tests with one warning and 56 Node tests. A first local browser run timed out during matchup selection. A repeat with the encrypted package in the image completed 20 Standard and 27 Fearless turns at 1440 and 390 px. Local Docker startup took 22.6 seconds in that run. It reached the 512 MiB limit including filesystem cache without an OOM kill. This does not establish capacity under concurrent load.

## Hosted verification · 2027-01-02

Chromium opened the root URL in fresh contexts with no login and landed on draft preparation. Both viewports fit the screen. Direct requests for game evidence and Match Explorer were blocked with HTTP 404. The GRID attribution image returned HTTP 200.

| Run | Result |
| --- | --- |
| First measured opening, 390 px | 40.28 seconds to the team selection button |
| Following opening, 1440 px | 2.60 seconds to the same button |
| Standard, 1440 px | All 20 turns completed, including five own picks and five own bans |
| Fearless, 390 px | 27 turns completed across two games, with ten locked picks and reset bans |
| Recommendations | Real origin, B12 opening bans, pick suggestions, risk and cost checks passed. The risk leader changed from opener to refit in game two. |

These are single observations in sequence, not a comparison of device speeds. Navigation timing starts when Chromium requests the URL and excludes the initial rollout. The first Render deployment took about three minutes from trigger to direct access. An idle wake and concurrent judges may have different timings. Automated checks verified that the preparation responses contained no historical draft sequences, per-game results or replay indices.
