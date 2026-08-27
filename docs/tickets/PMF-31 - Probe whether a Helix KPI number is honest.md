# PMF-31: Probe whether a Helix KPI number is honest

This is Helix’s **data-integrity subsystem**. It keeps running in the background after PostHog is connected (on connect, after we instrument, and on a schedule) and checks whether the live data is actually what the KPI cards need. If we then paint a live % we cannot stand behind, we become the thing that lied.

The probes below are **one targeted slice** — what we already tripped over on Nitrostack (identify, id shape, overlap, volume, unit, post-identify). More **generic** capabilities get added as we hit new failure modes. Do not freeze this ticket as “the” analytics QA spec.

After PostHog is connected, a KPI card may show a live %. This subsystem decides whether that number is a real person-level measure, a shaky proxy, or something we must not paint.

**Nitrostack** is the customer replay. Event names exist. Formulas hydrate. The number looks live — and still lies: almost nobody is identified, CLI and Studio IDs never overlap, and unique-user “deploy success” hits 100% while attempt-level is ~78%.

This ticket owns **probes** (one HogQL job each) and **Fold** (the step that turns probe rows into `ok` / `proxy` / `blocked`). Chart-pipeline Classify and Helix Present subscribe to that verdict.

It does **not** catalog dashboards, bind insights, or write PostHog charts. Nobody here creates a waiting funnel or duplicates a unit — that’s `PMF-33`.

Do this as **separate probe jobs plus Fold** — not one step that “looks at PostHog.” Probes and Fold are deterministic. A model does not pick `ok` / `proxy` / `blocked`.

Related:

- `PMF-30` — onboarding must not suggest a funnel we cannot join.
- `PMF-32` — binding a role to an event does not make the number honest.
- `PMF-33` — Classify **reads** Fold (`ok` / `proxy` / `blocked`).

Onboarding chat cannot watch production. People will connect existing telemetry (years of anonymous CLI ids). We’ll also instrument and still miss `identify()`. If we then paint a live % on a card, we become the thing that lied.

---

## Why event-name checks are not enough

We already “validate” cards against event-contract *names* (`validate_repo_backed`). Nitrostack would pass that. Event exists. Formula hydrates. Number looks live.

That is a different graph (KPI suggestion / playbook copy). Fixing the chat profile does not rewrite their historical events. This ticket is integrity of the **live number**, not “wrong playbook copy.”

Last 30d on their connected projects:

- Studio `deployment_upload_successful`: 99 uniq deployers, **5 identified**, 94 anonymous UUIDs. They had to log in to deploy. Identify is basically not firing.
- CLI `cli_build_completed`: ~460 distinct_ids, **0 identified**, ids aren’t even uuid/email — machines. One id with hundreds of builds. Reinstall = new “user.”
- Web signup: 0 identified. Whole web project: thousands of uniq, still 0 person email.
- Hashed distinct_ids: CLI ∩ Studio ∩ web = **0**. Unique counts on each side are not the same person. Do not divide unique CLI users by unique Studio users and call that a conversion rate.
- Unique-user deploy success hit 100% while attempt-level was ~78% (`count` started vs succeeded, plus failures).

---

## Pipeline

```
                    ┌─ IdentifyRate
                    ├─ IdShape
KPI + bindings ──►  ├─ Overlap ──────────► Fold ──► per KPI: ok | proxy | blocked
  + live events     ├─ VolumeSanity            │     (+ short why)
                    ├─ Unit                    │
                    └─ PostIdentify  (open) ───┘
                         ▲
                    add a probe when we trip a new failure
```

Not a second onboarding interviewer. Query PostHog (HogQL) first. Fold emits the verdict Present / Classify consume.

Fold does **not** say “skip CreateWaiting.” `blocked` still means no fake live %. The chart pipeline may still write an empty honest insight.

Runs when they connect PostHog, after we instrument, and on a schedule — that is the background loop, not a one-shot at onboard. Existing data is the main case.

---

## Agents (one job)

### IdentifyRate

**Does:** identified share on the bound activation / signup events (`$is_identified`, person email, whatever they use).

**Does not:** decide the KPI verdict. Does not look at overlap.

### IdShape

**Does:** `distinct_id` shape on the bound events — email vs uuid vs machine junk.

**Does not:** fold. Does not invent employees vs community.

### Overlap

**Does:** hashed overlap across PostHog projects on a shared key. Zero overlap → this probe fails for any KPI that needs one person on two surfaces.

**Does not:** merge their projects. Does not create a join funnel.

### VolumeSanity

**Does:** install ≪ build, one distinct_id eating the distribution, dead denominators.

**Does not:** retarget the KPI to a different event (that’s Match / CreateHonest).

### Unit

**Does:** this KPI is attempts vs people — `count` vs `uniq` on the same events. Nitrostack: unique-user deploy “success” ~100% vs attempt ~78%.

**Does not:** DuplicateUnit (chart pipeline). This probe only **flags** wrong unit. DuplicateUnit is what writes the other insight.

### PostIdentify

**Does:** we *said* we’d identify on Studio login — did it show up in the next N days, or did we ship dead captures.

**Does not:** re-instrument. Just notice.

### Fold

**Does:** read every probe row for that KPI. Emit `ok` / `proxy` / `blocked` + a short why.

Rule of thumb: overlap fail or junk denominator on a *rate* → `blocked`. Identify low / id shape junk / concentration → `proxy` or `blocked` depending on whether the number would still be a person census. Unit fail → `proxy` (don’t paint the uniq % as the KPI) — DuplicateUnit is someone else’s write.

**Does not:** run HogQL itself. Does not bind charts. Does not render the dashboard. Does not footnote 94 anonymous deployers under a 16% “funnel.” Does not let a model change the verdict.

**Out:** the only output of this whole pipeline. Chart-pipeline Classify and Helix Present subscribe to it.

---

## Probes stay an open set

The starting list above is **one identified, targeted capability set** — what we actually tripped over on Nitrostack + this playground. It is not the whole subsystem.

Next customer will break something else (bots, timezone, duplicate web pixels, identify-but-wrong-id, group analytics as people, …). Add a probe job. Point it at Fold. More generic checks belong here later. Don’t freeze this as “the” analytics QA spec. Don’t dump the new check into Fold.

A model may **draft** that new HogQL probe after we trip a failure. Shipping it is still “add a probe, point it at Fold” — Fold does not invent checks at runtime. A model may also turn Fold’s coded why into a sentence on the card. It must not upgrade `blocked` to `ok`.

---

## Acceptance

- This is a standing integrity subsystem, not a one-shot. New generic probes can be added without rewriting Fold.
- IdentifyRate, IdShape, Overlap, VolumeSanity, Unit, PostIdentify (and later probes) are separate. Fold is separate.
- Verdicts are rules + HogQL. A model may phrase the why or draft a later probe; it does not change `ok` / `proxy` / `blocked`.
- No job in this pipeline writes PostHog insights or Helix bindings.
- Cross-surface rate with overlap = 0 comes out `blocked`, not a live %.
- Unique-user 100% vs attempt 78% comes out as a Unit fail, not “the funnel is fine.”
- Chart pipeline can still CreateWaiting on `blocked`. This pipeline does not create that chart.

## Out of scope

- teaching surfaces in chat
- merging PostHog projects
- inventing community-vs-employee without a person property (CreateWaiting on the chart pipeline, if anything)
- Catalog / Match / Bind / Present / DuplicateUnit / CreateHonest
