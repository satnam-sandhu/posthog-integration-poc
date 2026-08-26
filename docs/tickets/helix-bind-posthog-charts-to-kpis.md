# Bind PostHog charts to Helix KPIs

After PostHog is connected, Helix should show this customer’s KPI cards with real charts — or empty / waiting cards. Never a live number we cannot stand behind.

**Nitrostack** is the customer replay this ticket is written against. Their boards already exist. Some charts use the right events with the wrong math (unique people instead of attempts). Some look like conversion but divide unique CLI users by unique Studio users — those IDs are not the same people.

This ticket owns finding, classifying, creating, binding, and presenting charts. It does **not** run integrity probes. Classify **reads** `ok` / `proxy` / `blocked` from `helix-data-integrity-agent.md`. That work is a sibling, not a step in this pipeline.

Do this as **nine small jobs, one each** — not one blob that “does PostHog.” Nothing catalogs *and* writes *and* paints the Helix card. “Agent” here means a bounded step, not a model. The path that binds and writes is deterministic.

Related:

- `helix-onboarding-surfaces-identity-kpis.md` / `onbaordingchatflowog.md` — onboarding must not suggest a funnel we cannot join.
- `helix-map-kpi-roles-to-event-catalogue.md` — playbook roles (`activated_users`) must be bound to catalogue events before this pipeline has a measure spec.
- `helix-data-integrity-agent.md` — do not paint a live % when the data is junk.

We are not building a second PostHog. Helix shows the Helix KPI set. Everything else stays behind a deep link.

Empty honest charts are allowed. A live 14.9% that is unique CLI users ÷ unique Studio users is not.

---

## Pipeline

```
                    ┌──────────────┐
                    │ Integrity    │  (other ticket)
                    │ ok/proxy/    │
                    │ blocked      │
                    └──────┬───────┘
                           │
KPI set ──► Catalog ──► Match ──► Classify ◄─┘
                                   │
            reuse ─────────────────┼──► Bind ──► Present
            wrong_unit ──► DuplicateUnit ─┘
            missing ─────► CreateHonest ──┘
            blocked_wait ► CreateWaiting ─┘
            wrong_fake ──► CorrectWrong ──┘
```

Runs after PostHog is connected, and when the KPI version changes. Nitrostack already has the dashboards — Catalog + Match are the main case.

Tag `helix` (or equivalent) on every insight DuplicateUnit / CreateHonest / CreateWaiting / CorrectWrong creates. Nothing Helix writes is untagged.

Create always in the PostHog **project that owns the events**. Use their existing projects. Do not invent a new one or merge theirs.

---

## Measure spec (what writers compile)

CreateHonest and CreateWaiting do not browse dashboards or invent events. They compile a **measure spec** for that KPI into one tagged insight.

The spec is:

- events (and which surface / PostHog project owns them)
- unit (`count` vs `uniq`, attempts vs people)
- shape (rate, count, trend, funnel, time-to)
- join / person-property rule, if the KPI needs one person across surfaces

Match uses the same spec to score inventory. DuplicateUnit starts from an existing insight and only fixes the unit. CreateHonest / CreateWaiting / CorrectWrong start from the spec.

Helix KPI rows today are often playbook roles (`activated_users / new_users`), not PostHog events. That is not enough to write. If the spec is missing, or Integrity said the rate cannot be joined, Classify must not send `missing` to CreateHonest — `blocked_wait`, or no card.

No spec, no write.

---

## Deterministic path, optional model

Catalog, Match, Classify, Bind, the four writers, and Present are rules, API, and query compile. Titles are hints only. Events + math decide reuse, missing, and fake.

A model is optional and sits **outside** those writes:

- Propose a measure spec from KPI copy plus Catalog’s event inventory. A schema check (or a human) accepts it. Writers only compile an accepted spec.
- Rerank or explain Match when the top scores are close, or when an insight is opaque HogQL / a saved action the parser did not flatten. It may not bind. If it cannot point at the spec’s events + math, the answer is still `missing` or `wrong_fake`.
- Draft a patched query when DuplicateUnit hits an ugly AST. Apply only if a checker confirms same events, intended math, and no `uniq(project A) / uniq(project B)`.

The model must not decide `reuse` from a similar title, invent events so CreateHonest has something to write, or override Integrity so Present can show a live %.

---

## Agents (one job)

### 1. Catalog

**Does:** walk every connected project → every dashboard → every insight. Pull name, description, query, events, `count` vs `uniq` / math, short_id, dashboard id.

**Does not:** decide if a KPI is honest. Does not write. Does not skip “Default” vs investor boards as a product call — emit everything; Match filters.

**Out:** inventory. That’s the only output.

### 2. Match

**Does:** for each Helix KPI, score inventory rows by **measure** (events + math), not similar titles. A board titled “Deployment Funnel” on the CLI project still matches if the events are Studio deploys.

Match events + math. Next customer’s boards will be titled something else. Do not freeze names.

**Does not:** bind. Does not create. Ranked candidates only (including “none”).

**Out:** per KPI, ordered candidate list.

### 3. Classify

**Does:** pick exactly one label per KPI, using Match + Integrity:

| Label | When |
|---|---|
| `reuse` | Honest chart already exists (right events, right unit, joinable if the KPI needs a person). |
| `wrong_unit` | Right events, wrong math (`uniq` people vs `count` attempts). |
| `missing` | KPI is honest to compute, inventory has nothing. |
| `blocked_wait` | Integrity blocked (no join / no community prop) — we still want a waiting chart. |
| `wrong_fake` | They have a chart that *looks* like the KPI but is the fake (CLI uniq ÷ Studio uniq, pricing CTA as paid, all shares as community). |

**Does not:** write PostHog. Does not render Helix. Integrity already said blocked — Classify still routes to a waiting chart; it does not skip CreateWaiting.

**Out:** one label + the candidate to act on (or none).

### 4. Bind

**Does:** persist `kpi_id → insight_id` (project, short_id). Only after reuse, or after a writer agent finished.

**Does not:** create insights. Does not duplicate. If Classify said `reuse`, Bind is the only writer-adjacent step (Helix DB, not PostHog). Bind stores the pointer.

**Out:** binding record.

### 5. DuplicateUnit

**Does:** one PostHog write — copy their insight, fix the unit (`count` not `uniq`, attempts not people). Tag Helix. Leave the original on their dashboard.

**Does not:** bind (Bind runs after). Does not invent new events.

**Then:** Bind the **new** id. Present that one.

### 6. CreateHonest

**Does:** one PostHog write — compile the accepted measure spec into a new insight in the surface’s project, because the KPI is measurable and inventory has nothing. Tag Helix.

**Does not:** handle blocked/join cases (that’s CreateWaiting). Does not “fix” a fake chart (that’s CorrectWrong). Does not invent events or browse Catalog.

**Then:** Bind → Present.

### 7. CreateWaiting

**Does:** one PostHog write — compile the same measure spec, then tighten it so the query cannot fake a number (person-level CLI→Studio funnel / time-to-deploy; community filter on a person prop or dedicated event). Stays empty until identify / the property exists. Show it on Helix as empty / waiting.

**Does not:** emit `uniq(cli) / uniq(studio)` so the card has a number. Does not bind a pricing CTA as free-to-paid. Does not invent a different measure than the spec.

**Then:** Bind → Present.

### 8. CorrectWrong

**Does:** one PostHog write — compile the honest measure spec when Match found a fake. Their old chart stays in PostHog. Helix must not keep pointing at it.

**Does not:** delete their dashboard tiles.

**Then:** Bind the corrected insight → Present.

### 9. Present

**Does:** Helix KPI card shows the bound insight (embed or replay). Deep link out. If Integrity said blocked, show empty — not a live fake %.

**Does not:** catalog, match, or write PostHog.

---

## What “waiting” must be (CreateWaiting / CorrectWrong)

- Download → deploy / time-to-deploy: same `distinct_id` in CLI and Studio. Empty until they identify. **Not** two headcounts.
- Community vs staff: person property or dedicated event. **Not** `compose_mcp_share_shared` as community.

---

## Nitrostack-shaped routing (first pass)

Same session as the other tickets (`d2e2dd3f-…`, KPI version `7a505b6f-…`). Example only — Match still scores events + math, not these titles.

| KPI | Classify (likely) | Who writes |
|---|---|---|
| Deploy success | `wrong_unit` if their funnel is uniq ~100%; else `reuse` | DuplicateUnit or Bind |
| Successful deploys over time | supporting trend — Match may attach to deploys/dev, not MAD | Bind if measure matches |
| MAD (unique deployers) | `missing` if they only have CLI MAU / Studio WAU on launch | CreateHonest on `deployment_upload_successful` uniq |
| Deploys / dev | `missing` or Bind volume+uniq if it exists | CreateHonest / Bind |
| CLI init→dev→build | not the Helix build→test→deploy KPI | Match must not Classify as `reuse` for that card |
| Download → deploy, time to deploy | `blocked_wait` or `wrong_fake` | CreateWaiting / CorrectWrong |
| Free → paid | `wrong_fake` if Cloud Conversion / pricing CTA; `blocked_wait` if no paid event | CorrectWrong / CreateWaiting |
| Test → deploy | `missing` (test pass ≠ test→deploy) | CreateHonest (same project, same person) |
| Community deploys | `blocked_wait` / `wrong_fake` on referrals | CreateWaiting / CorrectWrong |

---

## Acceptance

- This is **nine jobs + Integrity as an input**, not one “PostHog agent.”
- Catalog → Match → Classify → writers → Bind → Present is deterministic. A model may propose a spec or explain a close Match; it does not bind or write PostHog.
- CreateHonest / CreateWaiting / CorrectWrong compile an accepted measure spec. No spec, no write.
- Each writer has one PostHog mutation type. Bind only stores the pointer. Present only renders.
- Classify never writes. Catalog never classifies. Present never catalogs.
- `ok` KPIs show a bound insight, not only a HogQL scalar.
- `wrong_unit` → DuplicateUnit then Bind the duplicate.
- `blocked_wait` / `wrong_fake` → waiting or corrected honest query, possibly empty. No live cross-surface `kpi_activation_rate` on the card.
- Replay: nitrostack → download→deploy is not two uniques; CreateWaiting/CorrectWrong own that path.

## Out of scope

- onboarding chat / surfaces (other tickets)
- Integrity probe implementations (`$is_identified`, overlap = 0, concentration, …)
- merging PostHog projects
- replacing PostHog
