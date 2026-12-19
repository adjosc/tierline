# Tierline — AI paperwork agents for small auto suppliers (MVP)

Ten tools, ranked by client value. Each one runs rules-based checks (pass / fail is never
left to the AI), shows findings as error / warning / info, and drafts a document for a
person to approve or send back. Nothing is ever sent to a customer by the software.

| # | Tool | What it does | Rules / data it uses |
| --- | --- | --- | --- |
| 1 | RFQ quoting assistant | Pulls part, material, qty, stock, tolerance, finish and dates from an RFQ; prices each quantity break; compares with past quotes; go / no-go score; drafts the quote letter | `rules/shop.json` (rates, materials, finishes, capability) |
| 2 | PPAP preparation + package review | Element checklist and back-scheduled plan by level and reason; then the package review below | `tierline/elements.py`, customer rules |
| 3 | 8D assistant | Deadlines, containment coverage, 5-why depth, escape point, weak "operator error" causes, PFMEA / control plan updates, similar past issues; drafts the 8D | customer `eight_d_deadlines_days` |
| 4 | EDI release alerts | Parses X12 830 / 862; firm-window changes, shortages vs on-hand + capacity, past due, CUM mismatch, unknown parts; drafts buyer email | inputs |
| 5 | CSR tracker | Clause-by-clause diff of CSR revisions, changed numbers, "shall" checklist by topic, suggested rule entries | customer rules |
| 6 | Engineering change impact | Characteristic diff between revisions, every document that references a change, special characteristics, 10:1 gage rule, PPAP resubmission | inputs |
| 7 | Material cert check | Heat, grade, chemistry, mechanicals, melt country, certification statement | `rules/materials/specs.json` |
| 8 | IATF 16949 audit gaps | Clause coverage, stale records, mock-audit questions with evidence | `rules/iatf_clauses.json` |
| 9 | USMCA origin worksheet | RVC by net cost / transaction value, headroom, missing supplier statements, draft certification data elements | inputs (threshold confirmed by trade counsel) |
| 10 | Work instruction generator | Steps from notes, control-plan checks built in, PPE, key points; translation with the model | inputs |

Open **http://127.0.0.1:8000/tools**, pick a tool, press **Load sample**, then **Run**. Each
sample has planted problems; `tests/test_modules.py` checks they are all found. You can also
upload files (PDF, Excel, CSV, text) into one input field, e.g. a mill cert PDF into
`cert_text` or a CSR manual into `new_text`.

API: `GET /api/modules`, `GET /api/modules/{key}/sample`, `POST /api/modules/{key}/run` (JSON),
`POST /api/modules/{key}/run-files` (files + `field` + `inputs` JSON), `GET /api/runs`,
`POST /api/runs/{id}/decision`.

Every number in `rules/` is an example. Replace shop rates, material limits and customer
rules with the client's real data before using results.

## PPAP package review

Upload a PPAP package, get a review: missing elements, mismatched part numbers and
revisions, process steps missing from the PFMEA or control plan, out-of-tolerance
dimensions, low Ppk, high %GRR, PFMEA risks with no action, and customer-specific
requirements not evidenced. A person approves or sends it back. Nothing is ever
submitted to a customer by the software.

Rules decide pass or fail. The AI model (optional) only classifies unclear files and
writes the summary, so the review works fully offline in rules-only mode.

## Run it (Windows)

```powershell
cd $HOME\workspace\tierline
powershell -ExecutionPolicy Bypass -File .\setup.ps1   # once: venv, packages, sample data, tests
powershell -ExecutionPolicy Bypass -File .\start.ps1   # opens http://127.0.0.1:8000
```

Try it with the sample package in `samples\package_bracket\` (select all files, level 3,
customer "Example OEM (template)"). It has 7 planted problems; the review should find all 7.

## Choose the model

Edit `.env`:

| Mode | Settings |
| --- | --- |
| Rules only (default) | `TIERLINE_LLM_PROVIDER=none` |
| Claude API | `TIERLINE_LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...` (personal account) |
| Ollama | `TIERLINE_LLM_PROVIDER=local`, `TIERLINE_LOCAL_BASE_URL=http://localhost:11434/v1`, `TIERLINE_LOCAL_MODEL=llama3.1:8b` |
| LM Studio | `TIERLINE_LLM_PROVIDER=local`, `TIERLINE_LOCAL_BASE_URL=http://localhost:1234/v1`, model name as LM Studio shows it |

If the model can't be reached, the review still runs and uses the rules-based summary.

## What it checks

| Check | Severity | Rule |
| --- | --- | --- |
| Required elements by submission level | error / info | AIAG 18 elements; conditional ones (DFMEA, AAR, checking aids…) are "confirm" |
| Part number and revision consistency | error | Drawing revision is the reference |
| PFD ↔ PFMEA ↔ control plan | error / warning | Every flow step must appear in both |
| PFMEA risk without action | warning / error | RPN ≥ 100, or AP = H, with no action |
| Dimensional results | error | Marked NG, or measured outside LSL–USL (even if marked OK) |
| Initial process studies | error / warning | Ppk < 1.33 error; 1.33–1.67 warning |
| MSA | error / warning | %GRR > 30% error; 10–30% warning |
| Customer-specific requirements | per rule | Evidence terms from `rules/customers/*.json` |

Thresholds are in `.env`. Submission levels 2 and 4 use a simplified default; set the
real list per customer in the customer rules file.

## Customer rules

`rules/customers/example_oem.json` is a made-up template. Copy it, rename it, and fill it
from the real CSR documents in your customer's supplier portal.

## Project layout

```
tierline/
  agent.py       parse -> classify -> check -> summarize -> draft PSW
  checks.py      all deterministic checks
  classify.py    which PPAP element each file is (file name, content, then model)
  elements.py    the 18 PPAP elements and submission levels
  parsers.py     PDF, Excel, CSV, text
  llm.py         Claude API or local OpenAI-compatible server
  store.py       SQLite (data/tierline.db)
  api.py         FastAPI app, PPAP screen (static/index.html), tools screen (static/tools.html)
  modules/       the ten tools (base.py has shared helpers; __init__.py the ranked registry)
rules/customers/ customer-specific requirement packs
samples/         sample package generator with planted problems
tests/           end-to-end tests
```

## Known limits (MVP)

- Scanned PDFs have no text; OCR is not included yet (affects RFQ drawings, certs and PPAP scans).
- Quoting: cycle times are size-based estimates unless the estimator enters operations; it does not read CAD.
- EDI: reads LIN / SHP / FST segments of 830 and 862 only; no 866, 856 ASN generation or VAN connection.
- Tools screen takes JSON input (with a file-to-field option); friendly per-tool forms come next.
- USMCA and IATF outputs are worksheets and checklists, not legal or certification determinations.
- Table checks expect a header row with recognisable names (Op, RPN, Recommended action,
  LSL/USL/Measured, Ppk, %GRR). Unusual templates may need a mapping.
- Single user, local only. No login, no multi-tenant separation yet.

## Ground rules

Build and run this only on personal hardware and accounts, never with employer systems,
data or customer documents you aren't authorized to use.
