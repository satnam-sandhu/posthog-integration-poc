# PMF-32: Map playbook KPI roles to events that actually fire

Parent. Helix can suggest a KPI and stamp a playbook formula on it, then still have no idea which PostHog event is the numerator. The formula is roles (`activated_users / new_users`). The product only captures strings (`deployment_upload_successful`). Until those are bound, the card is copy — not a measure.

This work splits across Helix’s real seam. **KPI suggestion is not the start of the catalogue.**

| Child | When | Job |
|---|---|---|
| `PMF-34` | **Before** KPI suggestion | Repo catalogue, missing captures, instrumentation **plan**. No PostHog required. |
| `PMF-35` | **After** KPI suggestion | Bind playbook roles → catalogue. Implement the plan. Open a PR. |

The saved map is the start of the measure spec `PMF-33` compiles. `PMF-33` is a **sibling**, not a child: it still runs after PostHog is connected, because it walks *their* dashboards and writes insights.

**Nitrostack** is the replay (`7a505b6f-…`). Half the board is `kpi_activation_rate`. Helix never assigned `new_users` / `activated_users` to a real event. The playground guessed CLI vs Studio. This parent is that bind, done in two phases, not buried in dashboard code.

Related:

- `PMF-29` — one Helix project can hold every PostHog surface.
- `PMF-30` — do not bind CLI uniq and Studio uniq into one formula just because both events exist.
- `PMF-33` — chart writers need events + project + unit, not playbook role names.
- `PMF-31` — a bound formula can still be a dishonest live %. Binding ≠ honest.

---

## Why the names disagree today

KPI suggestion runs in `kpi_review` **before** scan and AST apply. Phase 1 cards are hypotheses from `product_profile`. The vector DB ranks playbook rows; it does not write formulae. Hydrate **copies** `required_events` slots (`activation_event`, `signed_up`), not `capture()` names.

So: catalogue the repo first (`PMF-34`), suggest KPIs with that status in view, then bind roles and ship the PR (`PMF-35`). Do not expect KPI generation to invent a dynamic formula from the repo.

---

## Order

```
repo (PMF-34) ──► catalogue + gaps + instrument plan
                 ──► KPI suggestion (sees catalogue status)
                 ──► bind roles + implement plan + PR (PMF-35)
                 ──► measure spec ──► PMF-33 (after PostHog connect) + PMF-31
```

If they never give us the repo, skip the instrument write. Catalogue is then whatever PostHog recorded after connect — `PMF-35` can still bind; `PMF-34` has nothing to scan.

Live volume and overlap are **not** this parent. `PMF-34`’s catalogue is **code** names. Anonymous CLI ids and ∩ = 0 stay `PMF-31` after connect.

---

## What “bound” means (PMF-35)

Playbook formula: `activated_users / new_users`  
Roles: `new_users`, `activated_users` (often `signed_up`, `activation_event`)

Persisted map: role → event(s) + surface/project, confidence `bound` / `unbound` / `blocked_join`.

Nitrostack-shaped (not frozen names):

| Role | Honest bind | Not a bind |
|---|---|---|
| Activation census | Studio `deployment_upload_successful` | CLI `cli_build_completed` |
| Deploy attempts | Studio start + success (`count`) | Unique-user funnel at 100% |
| CLI volume | `cli_build_completed` on CLI | Denominator for download→deploy |

Do not bind a pricing CTA as paid. Do not bind `compose_mcp_share_shared` as community.

---

## Acceptance (parent)

- `PMF-34` and `PMF-35` exist and are the only implementation slices.
- Catalogue exists before KPI suggestion when we have a repo.
- After suggestion, roles are bound or explicitly unbound; remaining holes ship as a PR.
- `PMF-33` is not blocked on this parent’s *start* — it is blocked on a measure spec, which `PMF-35` produces.
- Replay: nitrostack `activation_event` is not treated as a capture name.

## Out of scope

- Writing PostHog insights (`PMF-33`)
- Integrity probes (`PMF-31`)
- Onboarding slot copy (`PMF-30`)
- Merging PostHog projects (`PMF-29` is connect-many, not merge)
