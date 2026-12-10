# Submission packet — Night Watch (RUET CSE Fest 2K27, Byte City AI Hackathon)

The deployed service, the repository and the code are ready. Submit
through the official form before 10:00 PM on 10 December 2026. Keep
the deployment online and unchanged until the finalists are announced
(14 December, 10:00 PM, per the rulebook). No redeploys and no commits
after 10:00 PM.

## 1. Public base URL (Render, free tier)

Deployed and verified: `GET /health` returns 200 `{"status": "ok"}`,
and the Night 0 replay passes 7/7 against this URL.

Base URL (no trailing slash, no path): `https://night-watch-b278.onrender.com`

Deployed commit (branch `main`, Auto-Deploy off):
`e41b72a5e1dc8b3ac37f6a1ddcc0bddc486ead87`

## 2. GitHub repository

Repository: `https://github.com/sadiqdoingsomething/night-watch`
(branch `main`). It was created private during the build window and
must be made **public between 10:00 PM and 10:05 PM** on 10 December
2026 (repo Settings → Danger Zone → Change visibility → Public).
Do not push any further commits after 10:00 PM.

## 3. Explanation video

The video is `night-watch-explanation-video.mp4` (about 3 minutes: the
contract, the rule language, messy delivery, the ledger, verification).
Upload it as **Unlisted** to YouTube (or Google Drive, link sharing on)
and paste the link in the form — the form asks for a video link, and a
local file cannot be attached to it.

Video URL: `______________________________`

## 4. Form fields (copy-paste)

- **Team name, Team ID / reference, and team leader details:** as in
  the preliminary-round registration email (do not type them into
  this file — the form is the only place they go).
- **Base URL:** (from §1)
- **GitHub repository:** (from §2)
- **Deployed commit hash:** (from §1)
- **Explanation video:** (from §3)
- **Stack:** Python 3 standard library only; no third-party packages.
- **AI tools used:** An AI coding assistant (Muse) was used to write and
  review the code during the build window, as allowed by the rulebook.
  No model is called at runtime; the rule compiler, feature engine,
  ledger and ordering logic are hand-written code in this repository.

## 5. Last checks before submitting

```bash
./run_tests.sh            # parser tests, Night 0 replay, engine tests
curl -s <base-url>/health
curl -s -X POST <base-url>/decide -H 'Content-Type: application/json' \
  -d '{"session_id":"smoke","seq":1,"type":"SESSION_START","ts":"2026-12-10T22:30:00+06:00","received_at":"2026-12-10T22:30:00+06:00","config":{"night_start":"2026-12-10T22:30:00+06:00","night_end":"2026-12-11T04:00:00+06:00","hold_capacity_per_hour":5,"gap_timeout_ms":1500,"accounts":[{"account_id":"A-1","customer_id":"C-1","balance":1000}],"rules":{"version":"R-1","default":{"decision":"APPROVE","reason":"NONE"},"rules":[]}}}'
```
