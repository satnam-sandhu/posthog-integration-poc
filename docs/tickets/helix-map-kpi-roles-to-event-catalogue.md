# Map playbook KPI roles to events that actually fire

Helix can suggest a KPI and stamp a playbook formula on it, then still have no idea which PostHog event is the numerator. The formula is roles (`activated_users / new_users`). The product only captures strings (`deployment_upload_successful`, `cli_build_completed`). Until those are bound, the card is copy — not a measure.

**Nitrostack** is the replay. Same KPI version as the other tickets (`7a505b6f-…`). Half the board is `kpi_activation_rate`. Helix never assigned `new_users` or `activated_users` to a real event + project. The playground later guessed CLI build vs Studio deploy and painted a rate. That guess is this ticket’s job, done explicitly and saved — not buried in dashboard code.

This ticket owns the **role → event catalogue map** (and whether a role is still unbound). That map is the start of the **measure spec** `helix-bind-posthog-charts-to-kpis.md` compiles. It does not write insights, run integrity probes, or redesign onboarding questions.

Related:

- `helix-onboarding-surfaces-identity-kpis.md` / `onbaordingchatflowog.md` — do not suggest a cross-surface rate we cannot join. This ticket still must not bind CLI uniq and Studio uniq into one formula just because both events exist.
- `helix-bind-posthog-charts-to-kpis.md` — writers need events + project + unit, not playbook role names.
- `helix-data-integrity-agent.md` — a bound formula can still be a dishonest live %. Binding ≠ honest.

---

## Why the names disagree today

KPI suggestion runs in `kpi_review` **before** scan, PostHog connect, and AST apply. Phase 1 cards are hypotheses from `product_profile`. They are not reverse-engineered from `posthog.capture(...)`.

The vector DB does **not** write formulae. Retrieval ranks which playbook rows to show. After the draft, Helix strips whatever formula the model invented and **copies** `formula` / `required_events` from the matched playbook row. Those `required_events` are slots (`activation_event`, `signed_up`), not catalogue names.

Instrumentation uses a third vocabulary (event contracts / AST). It is allowed to disagree with the playbook. Nitrostack would still “pass” a name-only `validate_repo_backed` check.

So: **instrument if captures are missing, then bind roles to what actually fires, then treat unbound roles as not measurable.** Do not expect KPI generation to invent a dynamic formula from the repo. The formula stays institutional. The operands become real.

---

## Order

```
repo scan + PostHog catalogue ──► instrument missing captures (if we own the repo)
                               ──► bind roles → events (+ project / surface)
                               ──► KPI hydrate / filter (unbound = definition-only)
                               ──► measure spec ──► chart pipeline + integrity
```

If they connect existing telemetry and we never touch the repo, skip the instrument write. Catalogue is still whatever PostHog recorded (years of anonymous CLI ids included). Bind to that. Do not invent a capture so the formula looks complete.

Pass **instrumentation status** into KPI generation: which roles exist in code, which exist in PostHog with volume, which are missing. Generation may drop or mark cards. It must not hydrate `activated_users / new_users` onto a story we cannot bind.

---

## What to bind

Playbook formula: `activated_users / new_users`  
Roles: `new_users`, `activated_users` (today often listed as `signed_up`, `activation_event`)

Catalogue row: event name, PostHog project, surface if known, 7d volume, source (`posthog` / `repo`).

Map, per Helix project, persisted:

- role → event name(s) (small OR-set allowed)
- project_id / surface
- confidence: `bound` / `unbound` / `blocked_join` (cross-surface role pair with no identity)

Same role is bound once; several KPIs reuse it.

Nitrostack-shaped example (first pass, not frozen names):

| Role | Honest bind | Not a bind |
|---|---|---|
| Activation census | Studio `deployment_upload_successful` | CLI `cli_build_completed` |
| Deploy attempts | Studio `deployment_started` + success (count, not uniq) | Unique-user “funnel” at 100% |
| CLI volume | `cli_build_completed` on the CLI project | Denominator for download→deploy |
| Web signup | `core_auth_signup_verified` if it fires | Paid / identified person |

Do not bind `compose_mcp_share_shared` as community. Do not bind a pricing CTA as paid.

---

## Jobs (deterministic; model optional)

### Catalogue

**Does:** list events that exist. PostHog definitions + recent volume (all connected projects). Optional: `capture()` names from scan.

**Does not:** pick KPI roles. Drop Helix stubs (`activation_milestone_reached`) unless they appear here.

### BindRoles

**Does:** for each playbook role we care about, assign catalogue event(s) + project. Prefer volume + surface from onboarding over similar names.

**Does not:** write PostHog. Does not create insights. Does not merge projects. Does not fill a hole with a stub event.

**Out:** saved map. Unbound roles stay unbound.

A model may **propose** candidates when several events could fill a role. Accept only if the event is in the catalogue and the surface matches. It must not invent a name so CreateHonest later has something to compile.

### StatusToKpi

**Does:** hand the map + missing/unbound list to KPI hydrate. Unbound or `blocked_join` → no live formula operands; card stays definition-only or is not suggested as a rate.

**Does not:** regenerate the whole board from scratch as a second LLM pass unless the profile changed.

---

## Acceptance

- Playbook roles used on suggested KPIs are either bound to a catalogue event + project, or explicitly unbound — never silently equal to the role string.
- KPI generation / hydrate can see instrumentation + catalogue status. Missing captures do not get a fake operand.
- Cross-surface role pairs without a join are `blocked_join`, not `bound`.
- Chart-ticket measure spec can be filled from this map (events, project, unit still from playbook / onboarding). No spec if the role is unbound.
- Replay: nitrostack `kpi_activation_rate` cards do not treat `activation_event` as a capture name.

## Out of scope

- Writing PostHog insights (chart ticket)
- Integrity probes (overlap, identify rate, unit)
- Onboarding slot copy (surfaces / identity questions)
- Merging PostHog projects
- Inventing community vs staff from event names
