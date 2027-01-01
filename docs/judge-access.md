# Gameplanner review gateway

## Supervised use on the configured Windows host

Open **Aracne Judge.cmd**. The private workspace launcher checks the running app.
The source-only checkout expects the authorized services to be running already.
Both require the local Python environment, web dependencies and Playwright Chromium.
After installing the web dependencies, run `pnpm exec playwright install chromium`
inside `apps/web` if Chromium is missing. The standard Python installation includes
NumPy and SciPy for B12 inference. No research extras are needed for serving.

The rehearsal starts a temporary HTTPS listener on loopback, uses an isolated
browser profile, signs in with a temporary review pass and prepares the live
FlyQuest vs Cloud9 Kia report. Close the window to end the review. The certificate
and session database live in a temporary directory. No system trust changes,
public DNS or external forwarding are involved.

Run these checks from the workspace root in PowerShell with the canonical UI on
3371 and API on 8871. They read through the application with existing retention
and revocation checks. No new provider requests or model training are required.

```powershell
.\.venv\Scripts\python.exe scripts/verify_review.py --ready
.\.venv\Scripts\python.exe scripts/verify_review.py
```

The first command stops at the report. The second verifies rejected and valid
sign-ins, own recommendations, live ranking and cost, Standard at 1440 px,
Fearless at 390 px, game-two locks, logout and denied API access afterward.
The temporary test origin is local to that browser. Do not send it to judges.

## Independent remote service

Use the existing host with a separate dedicated HTTPS hostname. The personal
gateway remains on 3381. The review service listens only on 127.0.0.1:3382.
Both use the same local read services and depend on the host staying online.
Use a dedicated trusted TLS proxy that preserves the review Host and Origin,
forwards only to 3382, replaces client forwarding headers, disables caching
and request logging, and allows upstream responses up to 100 seconds.
Never expose the web or API ports or use the owner's hostname or credentials.

Run configure once on the host and enter the dedicated origin. It checks the
existing private configuration without opening the owner credential database.
Run serve as the host user under supervision for the review window.

```powershell
.\.venv\Scripts\python.exe -m nexus_gateway.review_cli configure
.\.venv\Scripts\python.exe -m nexus_gateway.review_cli serve
```

In another local, unrecorded terminal, issue one pass per reviewer. The example
uses the planned end of judging in UTC. Shorten it to the authorized access
window if needed. The pass is reusable until its expiry or revocation and
appears once. Record only the non-secret review ID for administration.

```powershell
.\.venv\Scripts\python.exe -m nexus_gateway.review_cli issue --until 2027-02-03T23:00Z
.\.venv\Scripts\python.exe -m nexus_gateway.review_cli status
.\.venv\Scripts\python.exe -m nexus_gateway.review_cli revoke (Read-Host "Review ID")
```

Use the dedicated login URL and communicate each code privately. Do not put
codes into URLs, screenshots, logs or Git. Sessions expire after 30 minutes idle
or four hours in total, bounded by the pass expiry. Revocation invalidates all
sessions of that pass on subsequent requests. Previously rendered content may
remain visible until navigation. Sign out and close the browser on shared devices.

Add `--draft-only` to the serve command to restrict authenticated use to Gameplanner, draft evidence, recommendations and static assets. This denies all catalog GET requests and redirects links to standalone match, series and Explorer pages to Gameplanner. Draft options and the preparation report still contain historical evidence. Test that mode locally with `python scripts/verify_review.py --draft-only`.

The review cookie and pass digests are separate from personal credentials.
Owner PIN, enrollment and passkey routes are unavailable. By default reviewers have the
same read-only catalog views and ranking routes as the application, including
Explorer. This is not a restricted subset of teams or games. Restrict access to authorized reviewers and leave external routing disabled if the selected scope exceeds permissions.

## Operational acceptance

- Check local health at /_gateway/health and check that private endpoints deny anonymous requests.
- Test from outside the host network before issuing invitations. Confirm TLS, the separate host, invalid code handling, B12, risk rankings, sign-out and revoked access.
- Confirm the owner can still sign in independently. Rehearse a restart of the review process under its actual supervisor.
- If an upstream or grant fails, stop external routing, revoke affected IDs and stop the review process. Keep the personal gateway running.
- Terminate access at the agreed deadline. Remove the external route, revoke remaining IDs and retire the review store under the local retention policy.
