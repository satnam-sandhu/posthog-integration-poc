# PMF-34: Catalogue the repo and plan missing instrumentation (before KPI suggestion)

Child of `PMF-32`. Runs **before KPI suggestion**. Does not need PostHog connected.

As soon as we have the repo, walk `posthog.capture` / event contracts. That is the first catalogue: names that exist in code, plus surface if the scan can tell.

## Does

- Build a codebase event catalogue (name, file/surface if known, source = repo).
- Diff against what this product should have (contracts / named surfaces from onboarding if already known). List **missing candidates**.
- Write an **instrumentation plan**: what to add, where, including identify if the surface needs a person. Do not open the PR yet.
- Emit an updated would-be catalogue (existing + planned). KPI suggestion can see this status so it does not assume captures that are not in the repo.

## Does not

- Wait for OAuth / PostHog volume.
- Invent playbook formulae from the repo.
- Bind `activated_users` to an event (`PMF-35`).
- Write insights (`PMF-33`) or run integrity probes (`PMF-31`). Live overlap and anonymous CLI ids are after connect.

## Acceptance

- Helix can produce a repo catalogue without a PostHog connection.
- Missing captures are listed with a plan, not silently treated as present.
- KPI generation can consume catalogue + plan status.
- Replay: nitrostack scan would show Studio deploy captures exist and CLI identify does not — the plan says so before any KPI card is written.
