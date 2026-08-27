# Helix backlog — proposed priority

This repo is the **measurement lab** for the P0 tickets below (honest KPI numbers, surfaces, catalogue, chart bind). Helix (`../helix`) owns onboarding chat and KPI suggestion. The **KPI library** and **authoring brief** are the measurement source of truth — not old Drive Phase 1/2 PRD dumps.

Items are in the order we need them handled. Links go to Plane.

---

## P0 — Do these first, in this order

1. **[PMF-2](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-2/) — KPI generation (ongoing)**
   Synthesize onboarding + repo + website into grounded KPI suggestions from the curated library — not generic or untrackable metrics.
   This is **in progress** and stays open as we keep tightening the library and how suggestion uses it.
   - **KPI library (single source of truth):** https://docs.google.com/document/d/1nUgbLu8b4a05gGFmP2NIjzJMSK2C7ct5/edit?usp=sharing&ouid=113170119175818123902&rtpof=true&sd=true — this is what the ingest pipeline turns into JSON, then vectors. Edit this document; that is the library.
   - **Authoring brief:** https://docs.google.com/document/d/1XrlWJCiuBRX2zNk66naVwDbR-KxWQZj6/edit?usp=sharing&ouid=113170119175818123902&rtpof=true&sd=true — how to write entries.
   If you change **structure or keys** in the library (fields, types, tags), update the authoring brief in the same change **and tell the engineers**. The pipeline and Helix code assume those keys.

2. **[PMF-29](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-29/) — One Helix project, many PostHog projects**
   A product like Nitrostack is CLI + Studio + Web. Helix must attach every PostHog project to one Helix project, not pick a single one.

3. **[PMF-30](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-30/) — Capture surfaces, required gates, and identity**
   Onboarding must name surfaces, which steps are required to activate, and whether identity joins across them — otherwise KPI suggestion invents fake funnels (e.g. CLI unique ÷ Studio unique).

4. **[PMF-32](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-32/) — Map playbook KPI roles to events that actually fire**
   Parent. A playbook formula (`activated_users / new_users`) is not a measure until those roles are bound to real captures.
   - **[PMF-34](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-34/) — Catalogue the repo and plan missing instrumentation** *(child, before KPI suggestion)*
   - **[PMF-35](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-35/) — Bind playbook roles and raise the instrumentation PR** *(child, after KPI suggestion)*

---

## P1 — Normal

- **[PMF-23](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-23/) — Chat file upload**
  Drag-and-drop files into chat for analysis / context.

- **[PMF-24](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-24/) — Repository context validation**
  Check the connected repo actually matches the product before deeper analysis.

---

## P2 — Lowest

- **[PMF-25](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-25/) — User journey deep dive**
  Go deeper on the journey when repo / product context does not match.

- **[PMF-26](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-26/) — Reduce chat turn time**
  Make chat responses feel faster.

- **[PMF-27](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-27/) — Natural language selection options**
  Predefined choices so users are not typing every request.

- **[PMF-28](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-28/) — Voice chat support**
  Voice in addition to text.

- **[PMF-31](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-31/) — Probe whether a Helix KPI number is honest**
  After PostHog is connected, decide if a live % is real, a proxy, or must not be painted.

- **[PMF-33](https://weplane.app.nitrocloud.ai/wekanproducts/browse/PMF-33/) — Bind PostHog charts to Helix KPIs**
  Find / classify / create / bind charts to KPI cards. Depends on a measure spec from PMF-32/35.
