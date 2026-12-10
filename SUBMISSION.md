# Submission packet — Night Watch (RUET CSE Fest 2K27, Byte City AI Hackathon)

Fill the three links, then submit through the official form before
10:00 PM on 10 December 2026. Keep the deployment online and unchanged
until the evaluation window ends (14 December, per the rulebook).

## 1. Public base URL (Render, free tier)

1. Push this repo to GitHub (see §2).
2. At <https://dashboard.render.com>, **New → Web Service → Build and
   deploy from a Git repository** → pick this repo.
3. Runtime: **Docker** (the included `Dockerfile` is used automatically).
   Health check path: `/health`. Leave everything else default; Render
   sets `$PORT` itself.
4. Wait for "Live", open `<base-url>/health` — it must return
   `{"status": "ok"}`.
5. Do **not** redeploy or change the service after submitting.

Base URL (no trailing slash, no path): `______________________________`

## 2. GitHub repository

Fastest path (GitHub CLI, one-time login):

```bash
cd ~/workspace/night-watch   # or wherever this folder lives
gh auth login                 # browser flow, once
gh repo create night-watch --public --source=. --remote=origin --push
```

Or create an empty repo on github.com and run:

```bash
git remote add origin https://github.com/<you>/night-watch.git
git push -u origin master
```

Repository URL: `______________________________`

## 3. Explanation video

The video is `night-watch-explanation-video.mp4` (about 3 minutes: the
contract, the rule language, messy delivery, the ledger, verification).
Upload it as **Unlisted** to YouTube (or Google Drive, link sharing on)
and paste the link in the form — the form asks for a video link, and a
local file cannot be attached to it.

Video URL: `______________________________`

## 4. Form fields (copy-paste)

- **Team name:** `______________________________`
- **Team ID / reference (from the registration email):** `__________`
- **Team leader name + email:** `______________________________`
- **Base URL:** (from §1)
- **GitHub repository:** (from §2)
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
