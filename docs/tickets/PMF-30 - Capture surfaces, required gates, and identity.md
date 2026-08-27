# PMF-30: Capture surfaces, required gates, and identity before cross-product KPIs

**Type:** Helix onboarding / KPI suggestion  
**Priority:** High — suggested rates can look live while measuring two unjoined populations  
**Source example:** Helix project `nitrostack` (`d2e2dd3f-c078-462f-8fed-a5ec719c584f`), session `419f5065-efc5-4a80-9679-d60912276664` (2026-08-21), KPI version `7a505b6f-3e9e-4d6f-b706-f139492a0996`

## Summary

Helix asks for a single platform enum and a list of funnel step *labels*. It does not ask which product surface each step lives on, whether a step is required to activate, or whether those surfaces share a person. KPI suggestion then hydrates most cards as `activated_users / new_users` (`kpi_activation_rate`) across CLI → Studio → Cloud. For multi-surface developer tools that is the wrong model.

## Problem

Nitrostack (and similar CLI + Studio + Cloud products) cannot treat unique CLI users as the same cohort as Studio deployers. Production deploy happens in Studio after login. CLI `distinct_id`s are mostly anonymous. Cross-surface rates are two headcounts, not a funnel.

Without this in the profile, Helix will keep writing journey copy that the playbook cannot measure.

## Evidence (Nitrostack, from Helix DB)

**What the PM said (platform):**

> its a CLI tool, web app and also a desktop app

Stored as `platform: "multi"` — no surface list.

**What the PM said (funnel):**

> developers download CLI build an mcp server with it, test it with nitro studio and then use it to deploy it to nitrocloud

Stored as four labels: `download CLI` → `build MCP server` → `test in Nitro Studio` → `deploy to Nitrocloud`. Activation was filled as `deploy MCP server to production` **without a dedicated activation question** (chat jumped from funnel to growth goals).

**What Helix suggested** (same version; formula column):

| Card | Formula / source |
|---|---|
| CLI Download to First Deploy Rate | `activated_users / new_users` (`kpi_activation_rate`) |
| Build → Test → Deploy Completion Rate | same |
| Nitrocloud Deployment Success Rate | same (attempt-level KPI, user-level formula) |
| Time to First Production Deploy | needs a joined CLI→Studio timeline |

Copy assumes one person walks CLI → Studio → Nitrocloud. Playground PostHog showed CLI builders ≫ Studio deployers, no shared `distinct_id`, and unique-user “deploy success” at 100% while attempt-level was ~78%. Studio unique deployers are the honest core-value census; CLI uniques are not.

Marketplace already splits buyer/seller. `developer_tool` does not. Funnel and activation are **not** in the min-info sufficiency model, so two labels is enough to complete onboarding.

## What Helix asks today (gap)

Askable chain: value prop → **platform (web / mobile / both)** → monetization → **funnel (2–8 strings)** → activation (one phrase) → growth / focus.

Not asked: named surfaces, required gates, which surface owns activation, whether identity joins across surfaces, which surface is the user census.

KPI prompt: align to `funnel` + `activation_event` + `platform`. Hydration still stamps cross-surface stories as `kpi_activation_rate`.

## What to change

Keep the current slot order. Add structure on funnel/activation, then a KPI-graph constraint.

1. **Surfaces** — named list (CLI, Studio, Web, Cloud). Per surface: login required?
2. **Funnel steps as objects** — `{ label, surface, required_for_activation }`. Nitrostack: CLI build is not the deploy denominator; Studio deploy is required for activation.
3. **Activation owns a surface** — “first production deploy” → Studio. That surface is the census for MAD / activation.
4. **Identity join** — same logged-in user / not joined / unknown. If not joined or unknown: **do not emit cross-surface rates**.
5. **Sufficiency** — if the funnel names two+ surfaces, follow up on gates + join (“To deploy, do they have to be in Studio?”). Do not treat unlabeled step poetry as sufficient.
6. **KPI graph** — if `identity_joinable` is false/unknown, do not hydrate `kpi_activation_rate` across surfaces. Keep per-surface KPIs (Studio MAD, Studio attempt success, CLI volume). Attempt KPIs must use event counts, not unique users.

## Acceptance

- Multi-surface profile cannot complete without surfaces + per-step surface + identity (or an explicit “unknown”).
- Suggested KPIs for a Nitrostack-like profile do not divide Studio deployers by CLI uniques.
- Activation-rate playbook only applies inside the activation surface (or after a confirmed join).
- Ticket example replay: same nitrostack answers produce per-surface cards + blocked download→deploy / time-to-deploy, not four `kpi_activation_rate` funnels.

## Out of scope

- Community vs employees (needs a person property, not a funnel slot).
- Merging PostHog projects (product instrumentation; Helix should *not pretend* they are joined).
- Scan-selected journeys (nitrostack session confirmed unrelated journeys such as Groups / Add Expense — separate bug).
