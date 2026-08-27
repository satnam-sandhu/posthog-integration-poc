# PMF-29: One Helix project, many PostHog projects

A Helix product is often several PostHog projects. **Nitrostack** is CLI + Studio + Web — three catalogues, one product. Helix today lets a PostHog project sit on more than one Helix project, but a Helix project can attach **only one** PostHog project. That is the wrong way around.

Treat it like GitHub: **many-to-many**. One Helix project holds every surface they connect. One PostHog project can still be reused on more than one Helix project if they already can.

This ticket owns the connect and storage model. It does not merge their PostHog projects, invent a shared `distinct_id`, or bind charts.

Related:

- `PMF-30` — surfaces live on different PostHog projects; onboarding has to name them.
- `PMF-32` / `PMF-33` / `PMF-31` — catalogue, charts, and integrity walk **all** connected projects, not the one we happened to pick.

---

## What is wrong today

- Helix project → one PostHog project.
- PostHog project → many Helix projects (already allowed).

Need: Helix project → many PostHog projects, without dropping the other direction.

If Nitrostack can only connect Nitrostudio, CLI and web never show up on the Helix dashboard. Overlap checks have nothing to overlap. Download→deploy is two products we never attached.

---

## What to change

Keep the existing OAuth connect. Change what we **store and select**.

1. Connect UI: add and remove multiple PostHog projects on one Helix project. Not a single dropdown that replaces the last pick.
2. Persist a row per project (id, name, host), not one foreign key on the Helix project.
3. Disconnecting one project must not drop the others.
4. Downstream reads (catalogue, HogQL, chart bind, integrity probes) iterate every connected project.

Do not invent a fourth PostHog project to “hold the join.” Events stay in the project that owns them.

---

## Acceptance

- One Helix project can have two or more PostHog projects selected and stored.
- Removing one connection leaves the rest.
- Helix projects that still have a single PostHog project keep working.
- Replay: nitrostack CLI + Studio + Web all attached to the same Helix project.

## Out of scope

- Merging PostHog projects
- Identity join across those projects (`PMF-30` / `PMF-31`)
- Writing or matching charts (`PMF-33`)
