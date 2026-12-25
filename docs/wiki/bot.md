# Matrix bot & chat delivery

Chat commands, the Matrix bot, alternative chat delivery and Wolfram|Alpha.

## Chat commands (Matrix or web)

```
!heute            today's units        (aliases: !daily)
!1 <answer>       warm-up
!2 <answer>       equation
!3 <answer>       challenge
<answer>          no prefix → next open task
!leicht !ok !schwer   feedback on the last unit
!erklärung        worked solution of the last task
!me               stats                (alias: !stats)
!weekly           weekly review (points, accuracy, streak, credits)
!highscore        leaderboard global   (alias: !lb)
!highscore freunde / lokal   leaderboard scopes
!hilfe            overview             (alias: !help)
```


## Matrix bot (messages & answers in chat)

`matrix_bot.py` is a full client (client-server API, long-poll `/sync`,
stdlib-only). It needs its own Matrix account, e.g.
`@mathquest-bot:matrix.example.org`, and either `MATHQUEST_MATRIX_TOKEN` or
`MATHQUEST_MATRIX_USER` + `MATHQUEST_MATRIX_PASSWORD`.

Flow:
1. The daily scheduler creates the units at `notify_hour` (default 08:00) and
   sends them as a DM to every linked Matrix user.
2. Answers in the DM are processed by the server directly (`!1 42`, `42`, …).
3. The first contact via `!start` creates a local account automatically
   (MXID → `users.matrix_user`), no web login needed.

Without bot credentials everything else keeps working; the daily message can
then be triggered via `POST /api/v1/admin/announce`.


## Chat delivery without a Matrix bot

EulerQuest needs **no** Matrix access at all. A cron job (e.g. Hermes cron,
`no_agent`) calls `POST /api/v1/bridge/tasks` with `X-Bridge-Key` at 08:00 and
delivers the answer verbatim into the chat. Answers from chat go back through
`POST /api/v1/bridge/answer`; `looks_like_answer()` filters out small talk
(`{"ignored": true}`) so ordinary messages never count as a solution.

Helper:

```bash
python3 scripts/bridge.py tasks          # daily message
python3 scripts/bridge.py answer "42"    # forward an answer (IGNORED on small talk)
```

The optional Matrix bot (`app/matrix_bot.py`, `MATHQUEST_MATRIX_*`) stays
available as an alternative but is off by default (`MATHQUEST_MATRIX_ENABLED=0`).


## Wolfram|Alpha

`WOLFRAM_APP_ID` enables the Full Results API (`v2/query`, `format=plaintext`).
For challenge tasks (quadratic, linear system, sequences) a cross-check line
is appended (“Wolfram|Alpha: x = 2, x = 3”); free-text word problems are
skipped because the short-answer pods are unreliable there. Tasks are always
generated and graded locally — without a key everything still works. Real
step-by-step pods are a pro feature of the API and not integrated.


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
