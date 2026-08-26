# Onboarding doesn't know about surfaces / identity, so KPI suggestion invents fake funnels

Went through nitrostack end to end (project `d2e2dd3f-c078-462f-8fed-a5ec719c584f`, session `419f5065-efc5-4a80-9679-d60912276664`, kpi version `7a505b6f-3e9e-4d6f-b706-f139492a0996`). The cards look specific. The maths is wrong.

## What actually happened

PM said:

> its a CLI tool, web app and also a desktop app

We stored `platform: "multi"`. That's it. No list of products.

Then:

> developers download CLI build an mcp server with it, test it with nitro studio and then use it to deploy it to nitrocloud

We turned that into 4 strings: download CLI → build → test in Studio → deploy to Nitrocloud. Chat never even asked activation as its own question — jumped to growth goals. Profile still got `activation_event: "deploy MCP server to production"` somehow.

KPI gen then stamped half the board as `activated_users / new_users` (`kpi_activation_rate`):

- CLI Download to First Deploy Rate
- Build → Test → Deploy Completion Rate
- Nitrocloud Deployment Success Rate (this one's supposed to be attempts, not people)

Plus time-to-first-deploy, which needs the same person in CLI and Studio.

Copy reads like one human walks that path. We do not have that person.

Pulled live PostHog for the three projects. CLI builders ≫ Studio deployers. hashed distinct_ids don't overlap. Studio `$is_identified` is basically unused. Unique-user "deploy success" showed 100% because everyone who started also succeeded once — there were still failed attempts (~78% if you count events). Studio unique deployers is the real "who shipped" number. CLI unique is machines / anon sessions. Dividing one by the other is nonsense.

To ship to cloud you go through Studio. That's the gate. Helix never asked that.

## Why onboarding lets this through

We ask: vp → platform (web/mobile/both) → monetization → funnel as 2–8 labels → one activation phrase.

We do **not** ask:

- what are the actual surfaces (CLI vs Studio vs marketing site vs cloud)
- which step lives where
- which steps are required to activate
- whether those surfaces share a login / distinct_id
- which surface you even count as "users"

Marketplace gets buyer/seller funnels. `developer_tool` gets nothing. Funnel + activation aren't in min-info either, so two slogans = profile complete. Then the KPI prompt says "align to funnel + activation" and playbook hydrates rates across products anyway.

## Fix

Don't rip up the slot order. Make funnel/activation actually structured, then don't let KPI graph lie.

1. Surfaces: named (CLI, Studio, Web, Cloud), login required y/n.
2. Funnel steps aren't strings. `{ label, surface, required_for_activation }`. For nitrostack, CLI build is not the denominator for deploy. Studio deploy is the gate.
3. Activation points at a surface. That's your census for MAD / activation. Here: Studio.
4. One identity question: same user across surfaces / not joined / dunno. If not joined or dunno, **do not suggest cross-surface rates**. Unbind them. Per-surface cards only.
5. If they named 2+ surfaces in the funnel, follow up. "Do they have to be in Studio to deploy?" Not "give me nicer step names."
6. KPI graph: `identity_joinable` false/unknown → no `kpi_activation_rate` spanning CLI and Studio. Studio MAD, Studio attempt success (`count` not `uniq`), CLI volume — those are fine.

Replay bar: same nitrostack answers should not spit out four fake conversion rates. Download→deploy and time-to-deploy stay blocked until they actually identify.

Related: `helix-map-kpi-roles-to-event-catalogue.md` — even a well-structured funnel still needs playbook roles bound to events that fire.

## Not this ticket

- community vs nitrostack employees — that's a person prop, we can't infer it from event names
- merging their PostHog projects — product problem, we just shouldn't pretend it's joined
- the scan journeys on this session were Splitwise garbage (Groups, Add Expense, …). separate mess
- mapping `activation_event` → a real capture name (catalogue ticket)
