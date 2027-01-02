# Aracne Gameplanner

**Prepare a matchup, test a ban, and see what changes before your next pick.**

This source review contains the canonical Next.js workspace, the FastAPI routes, Nexus Data Core and the ranking implementations. The configured presentation host runs the product with an authorized competitive catalog. A source checkout does not include that catalog, player or team assets, personal gateway configuration, secrets, or fitted parameters. The small synthetic fixture is for automated regression tests.

## Online judge access

[Open Aracne Gameplanner](https://aracne-gameplanner.onrender.com/) · [Walkthrough](WALKTHROUGH.md)

Open the link on mobile or desktop. No account or access code is required. The free instance can take about a minute to wake up. Keep the tab open while it starts.

The live draft uses real competitive history and fitted rankings. Public evidence shows aggregate counts. Individual game replays, the sequence playbook and Match Explorer remain private. Champion and team initials stand in for optional artwork.

## Try a matchup

Open the scouting workspace. Choose LCS for both teams, FlyQuest on Blue and Cloud9 Kia on Red. Select Blue as your perspective. Plan first pick and a BO3. Analyze Cloud9 Kia. Check the pick shortlist and B12 ban targets, then open Draft.

1. Preview a ban, confirm it and try Undo. Confirm a different move. Opponent turns show likely responses.
2. After six bans, open Live Draft Analysis and Evidence. Pick Risk orders candidates the opponent might remove before your next pick. Strategic Cost shows what losing one would do to role coverage and alternatives.
3. Play the series in Fearless. Record a practice result. Ten confirmed picks carry forward and bans reset. Inspect the next pick window after the opening bans of game two.

## Implementation map

| Decision | Implementation |
| --- | --- |
| Evidence and valid history | [Preparation](packages/data_core/nexus_data_core/draft_preparation.py) and [routes](apps/api/nexus_api/draft_routes.py) |
| Pick priorities and baseline bans | [Shared ranking](apps/web/lib/draft-recommendations.ts) |
| Opening bans | [B12](packages/data_core/nexus_data_core/ban_clean.py) and [candidate features](apps/web/lib/ban-clean.ts) |
| Pick Risk | [Serving](packages/data_core/nexus_data_core/fearless_risk.py) and [live analysis](apps/web/components/draft-intelligence.tsx) |
| Reversible practice | [Simulator](apps/web/components/draft-simulator.tsx) |

B12 uses eligible two-team opening evidence. Later games use B6 for tactical bans. Standard uses S3 and S2. Fearless uses S3 in game one and can use F6 for later pick-only windows, with F4 for remaining rankings. Insufficient evidence, unavailable artifacts and unsupported contexts can trigger fallback. These are decision aids, not estimates of a causal win probability.

## Check the source

Use Python 3.12, Node.js 24 and pnpm 11.25.0. PowerShell from this directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:NEXUS_DATABASE_URL = "sqlite:///:memory:"
.\.venv\Scripts\python.exe -m pytest
Set-Location -LiteralPath apps/web
pnpm install --frozen-lockfile
node --test tests/*.test.mjs
pnpm lint
$env:NEXT_PUBLIC_NEXUS_DATA_MODE = "grid-canonical-history"
$env:NEXT_PUBLIC_API_URL = "/api"
$env:NEXUS_API_PROXY_TARGET = "http://127.0.0.1:8871"
pnpm build
```

The build verifies compilation. The operational path requires the separately provisioned read-only canonical service and matching active model revisions. Never point tests at a retained catalog.

## Deploy a review instance

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/bnovelorotger/aracne-gameplanner)

Operator setup only. The default service starts locked with no dataset or valid codes.
Read the [private provisioning and verification guide](docs/render.md) before granting access.

## Optional private rehearsal

Use the [review gateway runbook](docs/judge-access.md) for a disposable HTTPS rehearsal
or a separately routed judge service. The real host must already have the licensed
runtime. This checkout includes the gateway code without credentials, private
configuration or the fitted parameters.

## Operator checks

Use a fresh session on the authorized host with the canonical UI already on loopback port 3371, its API on 8871 and Playwright Chromium installed. From apps/web:

```powershell
node scripts/gameplanner.mjs --ready
node scripts/gameplanner.mjs
node scripts/gameplanner.mjs --present
```

The first command verifies the starting report. The second runs Standard at 1440 px and Fearless at 390 px. The third leaves a temporary, interactive browser at the report for the reviewer. Close its window to finish. These commands do not configure external access or send input to a provider.

## License and data

Original project code is available under the [MIT License](LICENSE). Third-party assets, trademarks, licensed competition data, and fitted model artifacts are excluded from that grant. This repository does not include the competition database, model files, private evidence reports or access codes. The application displays the required attribution and non-endorsement notices.
