# PMF-35: Bind playbook roles and raise the instrumentation PR (after KPI suggestion)

Child of `PMF-32`. Runs **after KPI suggestion**. Playbook roles exist; `PMF-34` already has a repo catalogue and an instrument plan.

## Does

- Map each playbook role (`activated_users`, `signed_up`, …) to catalogue event(s) + surface/project. Persist `bound` / `unbound` / `blocked_join`.
- Do not bind CLI uniq and Studio uniq into one rate just because both events exist (`PMF-30`).
- Whatever the map still needs and the plan already named: **implement instrumentation and open a PR**.
- Hand the saved map to KPI hydrate and to `PMF-33` as the measure spec’s events. No spec if unbound.

## Does not

- Require PostHog to **start** the map — repo catalogue is enough. Live volume, when connected, only confirms.
- Create or bind PostHog insights (`PMF-33`).
- Decide `ok` / `proxy` / `blocked` (`PMF-31`).

## Acceptance

- Suggested KPI roles are bound to catalogue events or explicitly unbound.
- Remaining holes from the plan ship as a PR, not as a fake operand on the card.
- Replay: nitrostack `kpi_activation_rate` does not treat `activation_event` as a capture name; Studio deploy is the census bind; download→deploy stays `blocked_join` until identify exists.
