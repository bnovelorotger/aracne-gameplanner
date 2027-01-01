# Render judge service

[Deploy to Render](https://render.com/deploy?repo=https://github.com/bnovelorotger/aracne-gameplanner) creates one free Docker web service. Use this link as operator only. Give reviewers the resulting HTTPS origin and individual codes privately. Render provides TLS and RENDER_EXTERNAL_URL. Only the draft gateway listens on PORT. The UI and API bind to loopback.

## Deployment checks

Deploy without secrets first. GET /_gateway/health should return 200, /auth/login should show Judge access and an anonymous POST to /api/enrichment/draft/v1/options should return 401. No code works in this state. Health confirms startup, not ranking availability. Automatic deployments are disabled to prevent unaudited public source updates from running with private data. Deploy a reviewed commit manually.

## Private inputs

Only an operator authorized for the exact hosting and retention scope can provision real inputs. Stop writers and verify the active source, permissions, revocations and model revisions before each export. Use a protected directory outside all repositories. The archive is sensitive and unencrypted. Never commit it, put it in Docker, attach it to a release or expose it publicly.

From a source installation with the current authorized catalog and model directory:

```powershell
$env:NEXUS_ENVIRONMENT = "grid-canonical-history"
python -m nexus_gateway.snapshot $privateZipPath $activeModelRoot
```

Record the SHA-256 printed on successful completion. Discard any partial export after failure. The archive contains only the initial catalog gate, canonical SQLite file, eight bound model or calibration files and their original file identity. The loader checks a separately configured digest, exact member names and original model bindings before assigning the restored file identity to ephemeral copies. Original parameters stay unchanged.

Set these secrets on the service, never in the blueprint:

- REVIEW_SNAPSHOT_URL — direct private HTTPS download from approved storage. No redirects. Must remain available for restarts. A local Docker rehearsal can omit this URL and bind the file read-only at /run/private/runtime.zip instead.
- REVIEW_SHA256 — lowercase archive checksum from the trusted export.
- REVIEW_PASSES — JSON object mapping SHA-256 hex digests of independent, randomly generated 32-character ASCII codes to integer Unix expiration times within 60 days. Generate codes with Python secrets.token_urlsafe(24) in a private credential workflow. Never send codes to application logs or Git.

On restart, sessions end and the service restores a fresh copy. Do not rely on the free filesystem for storage. For withdrawal or revocation, suspend the service immediately, invalidate the old download, remove grants and replace the snapshot only after reconciliation. An offline snapshot cannot detect changes on the original machine. Remove private copies at the end of the approved window.

Before sharing, test invalid and valid codes, real recommendations, mobile Fearless carryover, logout and denied follow-up API access. Repeat after idle shutdown. Check logs for memory pressure and cold-start duration. See [Render free limits](https://render.com/docs/free) and [Blueprint documentation](https://render.com/docs/blueprint-spec).

## Trial record · 2027-01-01

[Hosted sign-in](https://aracne-gameplanner.onrender.com/) deployed from 9f2e089. The initial deployment was locked, without a snapshot or valid passes. From apps/web with Playwright Chromium installed, run the following check once per deployment. Each run consumes two rejected login attempts.

```sh
node scripts/check-render.mjs
```

The check passed at 390 and 1440 pixels. Warm navigation to the heading took 1.07 and 0.87 seconds respectively on the second run. Anonymous API requests returned 401 with no-store. These times exclude report generation and cold starts.

Local Docker verification with separately authorized inputs passed 20 Standard turns and 27 Fearless turns including ten game-two locks, authenticated ranking requests, logout and denied follow-up access. A first local run timed out during scouting. A repeat with the Linux host kept active passed under a 512 MiB limit, reaching that ceiling including file cache. The test did not simulate the hosted CPU quota. Python tests passed (75 with one warning), Node tests passed (56), and the production build and lint checks passed.
