# API Automation Framework — Explainer & FAQ

*A plain-language walkthrough of what this framework does and why, plus a prepared Q&A for
manager and team discussions. Written 2026-07-22 against the current state of the `hierarchy`
branch (175 test functions across 12 test files).*

---

## 1. What this is, in one paragraph

This is a **Python + pytest framework that tests the DIGIT health-campaign backend through its
REST APIs directly** — no UI involved. It logs in as a real user, calls the same APIs the mobile
app / web console would call (create a project, register a household, assign staff, log a
complaint, move stock, etc.), and checks the responses are correct. It covers **17 microservices**
end-to-end: Individual, Household, Boundary, Facility, Product, Project (+ Staff/Resource/
Facility/Beneficiary/Task sub-modules), HRMS, MDMS, PGR, Localization, Referral Management, and
Stock.

---

## 2. Why it exists (the business case)

- **Campaigns depend on a chain of services working together** (boundary → project → staff →
  facility → beneficiary → stock). A bug in any one link breaks the field app. Manual testing of
  this chain for every release is slow and error-prone.
- **Multiple environments/countries** (Mozambique/MICROPLAN, Nigeria, demo tenants) reuse the same
  services with different boundary hierarchies and config. Automation lets the same suite run
  against any of them by swapping `.env` values — no code changes.
- **Fast regression feedback**: the full suite runs in minutes and plugs into GitHub Actions, so
  breaking changes are caught on every push/PR instead of at UAT.
- **Audit trail**: every run produces an HTML dashboard, JUnit XML, and a saved JSON of the exact
  request/response for any failure — useful evidence when reporting a bug to a dev team.

---

## 3. How it actually works (architecture, plain English)

```
.env  →  config.py  →  test file
                          │
                          ├─ auth.py           gets an OAuth token (cached per service)
                          ├─ data_loader.py     loads a JSON payload template from payloads/
                          ├─ request_info.py    stamps standard RequestInfo + logged-in user info
                          ├─ entity_factory.py  fills in dynamic fields (UUIDs, boundary codes, IDs)
                          ├─ api_client.py      sends the HTTP request, attaches the bearer token
                          └─ crud_helpers.py /
                             search_helpers.py  shared assert/search/poll logic reused across services
                          │
                          ▼
                  assertions (status code, response body, cross-check via search)
                          │
                          ▼
            conftest.py hooks → output/test_results.json + reports/dashboard.html
                               → output/failed_requests/<test>.json (only on failure)
```

**Key idea:** every test is really two things —
1. A **helper function** (e.g. `create_project_staff_bulk`) that does the actual API call and
   returns data. No assertions live here so it can be reused as a *dependency builder* by other
   tests.
2. A **test function** (`test_...`) that calls one or more helpers to set up prerequisites, then
   asserts on the outcome it actually cares about.

This is why a test like `test_create_project_staff_bulk` internally also creates a project and an
employee first — those are dependencies, not the thing under test, so they're built via helpers
and only the staff-bulk-create step is asserted directly.

### Config-driven, not hardcoded
`utils/config.py` reads everything (base URL, tenant, boundary hierarchy code, boundary type,
service names) from `.env`. To point the exact same test suite at Nigeria instead of Mozambique,
you change `.env` values — no test code changes. This was a deliberate refactor (see the
`BOUNDARY_HIERARCHY_CODE` / `BOUNDARY_CODE` / `BOUNDARY_TYPE` variables) because the two countries
use different boundary hierarchy trees and level names (e.g. Mozambique's root is `PAYS`, Nigeria's
is `COUNTRY`).

### Positive vs. negative tests
Every test is tagged `@pytest.mark.positive` or `@pytest.mark.negative` so either half can be run
in isolation (`pytest -m positive`). Negative tests deliberately send bad input (invalid tenant ID,
missing required field) and assert the API correctly rejects it.

---

## 4. What's covered today (accurate as of this branch)

| # | Service / Module | Test file | Test functions |
|---|---|---|---|
| 1 | Boundary | `test_boundary_service.py` | 3 |
| 2 | Facility | `test_facility_service.py` | 9 |
| 3 | Household + Household Member | `test_household_service.py` | 20 |
| 4 | HRMS (employee) | `test_hrms_service.py` | 5 |
| 5 | Individual | `test_individual_service.py` | 9 |
| 6 | Localization | `test_localization_service.py` | 4 |
| 7 | MDMS (master data, schemas) | `test_mdms_service.py` | 12 |
| 8 | PGR (complaints) | `test_pgr_service.py` | 5 |
| 9 | Product / Variant | `test_product_service.py` | 11 |
| 10 | Project + Staff/Resource/Facility/Beneficiary/Task + campaign/hierarchy chaining | `test_project_service.py` | 51 |
| 11 | Referral Management (Side Effect, Referral, HF Referral) | `test_referralmanagement_service.py` | 27 |
| 12 | Stock (transactions + reconciliation) | `test_stock_service.py` | 19 |
| | **Total** | | **175** |

Roughly **132 positive / 44 negative** tests (a few tests carry both markers). Operations exercised:
Create, Search, Update, Delete, Upsert, and one full PGR create→assign→resolve workflow test.

> `TEST_CASES_SUMMARY.md` in this repo currently shows 113 tests — that file is stale and predates
> the Stock, Referral Management, and hierarchy-chaining additions. Worth regenerating before
> sharing externally.

---

## 5. Running it & what you get back

```bash
pytest tests/ -v                                          # everything
pytest -m positive                                         # only happy-path
pytest -m negative                                          # only failure-path
pytest tests/test_project_service.py::test_create_project_staff_bulk -s -v   # one test
pytest tests/ --html=reports/report.html --self-contained-html               # HTML report
```

- **`reports/dashboard.html`** — auto-generated after every run (via `conftest.py` →
  `pytest_terminal_summary`) with pass/fail counts and per-test detail.
- **`output/failed_requests/<test_name>.json`** — for any failing test, the exact request URL,
  payload, response status, and body get dumped here automatically. This is usually the first
  thing to open when triaging a failure.
- **CI**: `.github/workflows/api-tests.yml` runs the full suite on every push/PR to `main`/`product`
  and on manual trigger, publishes an HTML + JUnit report as a build artifact, and posts a test
  summary on the PR via `dorny/test-reporter`. Credentials come from GitHub Secrets, not `.env`.

---

## 6. Known limitations (be upfront about these)

- **API-level only** — no UI/mobile-app testing, no visual regression, no performance/load
  testing.
- **Environment-dependent** — a run targets exactly one environment/tenant at a time (whatever
  `.env` points to); there's no built-in matrix run across all countries in one command yet.
- **Some tests build a dependency chain internally** (e.g. staff-bulk test creates a project +
  employee first). If the *dependency* API is broken, the failure will show up in a test whose
  name suggests a different feature — worth knowing when triaging.
- **Bearer tokens are cached per service for the process lifetime** (`utils/auth.py`); a long test
  run against a slow-to-expire-token environment is fine, but if the environment's token TTL is
  short, cached tokens could go stale mid-run.
- **No secrets in the repo** — `.env` is gitignored; CI uses GitHub Secrets. Never paste a real
  token/password into a shared doc, ticket, or Slack message.

---

## 7. Anticipated questions — with answers

### From a manager

**Q: What does this actually protect us from?**
A: Regressions in the campaign backend chain — e.g. a change to the project service that silently
breaks staff assignment, or a boundary hierarchy change that breaks facility mapping. It runs
automatically on every push/PR, so these are caught before QA/UAT rather than after.

**Q: How much of the product is covered?**
A: All 17 backend microservices used in the health-campaign flow have at least create/search
coverage; the larger ones (Project, Household, Stock, Referral Management) also cover
update/delete and negative/error paths. It does not cover the mobile app UI or performance.

**Q: How do we know the tests themselves are trustworthy (not just green by default)?**
A: Each test asserts on a real response — status code plus, for most flows, a follow-up search to
confirm the entity actually exists with the expected data (not just that the create call returned
202). Negative tests separately confirm bad input is rejected, so a test can't pass by accident on
a broken "accepts everything" API.

**Q: What happens when a test fails — do we get evidence, or just "fail"?**
A: Every failure auto-saves the full request (URL + payload) and response (status + body) to
`output/failed_requests/`, plus an HTML dashboard summary. That's enough to open a bug ticket
without re-running anything.

**Q: Can this run against a new country/environment without new code?**
A: Yes — that was a deliberate design goal. Environment specifics (base URL, tenant, boundary
hierarchy code/type) live entirely in `.env`. Swapping to a new country means updating `.env`
values, not test code — already proven across Mozambique (MICROPLAN) and Nigeria (NIGERIA)
hierarchies.

**Q: What's the ongoing maintenance cost?**
A: Adding a new service test means adding a payload template + a small test file following the
existing pattern (documented in `README.md`) — typically low effort since the client/auth/config
layer is already shared. The main ongoing cost is updating tests when an API's payload contract
changes.

### From a team member / engineer

**Q: Why do some tests return 202 and just check the status code instead of the actual data?**
A: Some DIGIT bulk endpoints (e.g. `staff/v1/bulk/_create`) are async — they always return `202`
with no entity data in the body. The test then does a **follow-up search** call to confirm the
entity was actually persisted with the right values, since the create response alone can't prove
that.

**Q: How is auth handled — do we log in for every single test?**
A: No. `get_auth_token(service)` caches the token per service for the life of the process
(`utils/auth._token_cache`), and `conftest.py` clears that cache at the start of each full pytest
session. So one login per service per run, not per test.

**Q: Where do I add a payload for a new endpoint?**
A: Drop a JSON template under `payloads/<service>/`, load it with
`load_payload("service", "file.json")`, and inject dynamic values (tenantId, IDs, UUIDs) in Python
before sending — payload files are templates, not final requests. See `README.md`'s "Writing
Tests" section for the full pattern.

**Q: What's the difference between a "helper" and a "test" function in these files?**
A: Helpers (no `test_` prefix, no asserts) do one API call and return data — they're the reusable
building blocks. Test functions (`test_...`) orchestrate helpers to set up state, then assert on
the thing actually under test. This lets, e.g., `create_individual_project()` be reused as a
dependency by a dozen different project-staff/resource/facility tests without duplicating logic.

**Q: Why does the boundary search test omit `boundaryType` from the query?**
A: Because the root boundary level name differs per hierarchy (Mozambique's root is `PAYS`,
Nigeria's is `COUNTRY`). Omitting `boundaryType` (with `includeChildren=true`) lets the API resolve
the actual root automatically instead of us hardcoding a level name that only works for one
country.

**Q: How do tests avoid stepping on each other's data?**
A: Mostly by generating fresh UUIDs/clientReferenceIds per run and creating their own dependency
chain (project, employee, etc.) rather than relying on fixed seed data. `output/ids.txt` is cleared
at the start of every session.

**Q: Can I run just the test I'm working on without the whole suite?**
A: Yes: `pytest tests/test_project_service.py::test_create_project_staff_bulk -s -v`. `-s` shows
the `print()` progress lines each test emits (useful since most tests print each setup step).

**Q: Where do credentials come from in CI vs. locally?**
A: Locally from `.env` (gitignored, never committed). In CI, from GitHub Actions Secrets injected
as env vars in `.github/workflows/api-tests.yml` — the workflow never reads `.env`.

---

## 8. Suggested next steps before presenting this

- Regenerate `TEST_CASES_SUMMARY.md` so the numbers you show match the 175 total above (currently
  stale at 113).
- Decide whether to demo a live run (`pytest tests/test_project_service.py::test_create_project_staff_bulk -s -v`) or just walk through the dashboard/report artifacts — a live pass is usually the
  most convincing 30 seconds of any of these conversations.
