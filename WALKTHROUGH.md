# What to test in Gameplanner

[Open Gameplanner](https://aracne-gameplanner.onrender.com/). Start with FlyQuest on Blue and Cloud9 Kia on Red in LCS. Select the Blue perspective, first pick and BO3. Analyze Cloud9 Kia and open Draft. Choose your own actions. The hosted version shows aggregate evidence without individual replays.

| Reviewer action | Expected behavior | Interpretation |
| --- | --- | --- |
| Review both teams before any move | Suggested picks and B12 bans | The two lists have different objectives. Pick priorities weigh usage, pairs, matchup advantage, performance and overlap. B12 targets opposing choices while excluding known critical losses. |
| Confirm a ban, then undo it | The champion leaves the available pool, then returns | A recommendation is a preview until the user confirms. |
| Reach the first pick in Standard | Three Pick Risk candidates and strategic alternatives when supported | Risk concerns the opponent's next opportunities to remove a champion. Cost concerns our remaining options. |
| Compare an alternative pick | Coverage and available options reflect the current board | An available flex pick may keep more than one assignment feasible. |
| Finish game one in Fearless | Ten picks locked for both sides, earlier bans free | The second draft starts with a depleted pool. Its own ban recommendations use B6. |
| Reach the first pick of game two | F6 leads an eligible pick-only window | The ranking accounts for the completed game. A different prefix can require a different branch. |

## Verified rehearsal

On 31 December 2026 the local Chromium walkthrough selected FlyQuest and Cloud9 Kia within LCS, first position, BO3. It used the existing canonical application. The Standard run completed 20 turns at 1440 px. The Fearless run completed 20 turns and seven more at 390 px. Both detected B12 on own opening bans, saw own pick suggestions, checked the risk response and rendered risk and cost panels, and verified disabled confirmed actions. Fearless also checked the change in leader, ten inherited locks and a released ban. Neither run showed horizontal overflow at the measured turns.

The rehearsal checks serving and interactions. It does not measure predictive accuracy, estimate coaching outcomes or simulate a physical phone network. The code review checkout excludes the host's data and fitted parameters. Ordinary source tests use disposable fixtures.
