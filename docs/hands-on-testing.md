# Hands-on Floki acceptance testing

Use the branch referenced by the implementation PR. The dashboard is loopback
only by default. Keep the original desktop lab and Floki workspace distinct.
A local model needs to be installed before the worker can actually execute
objectives. An offline worker queues work; the UI does not fake responses.

## Quick start (macOS or Linux)

```sh
git clone --branch agentic-os-phase-1 https://github.com/BLOODWYROM/NeuroOS.git
cd NeuroOS
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[documents]'
ollama pull qwen2.5:3b-instruct
```

Install Ollama separately using its official installer and make sure it is
running. Start a worker in one terminal and the dashboard in a second terminal
from the same repository / environment:

```sh
source .venv/bin/activate
neuroos worker --model qwen2.5:3b-instruct --concurrency 2
```

```sh
source .venv/bin/activate
neuroos dashboard
```

Open http://127.0.0.1:8765. Use a stronger compatible model if the small
test model struggles with complex objectives. The CI model test is a small
real acceptance test, not a guarantee that all complex prompts succeed.

## Test checklist

| Objective / test | Expected observable behavior |
|---|---|
| Direct chat: Explain recursion simply | Actual streamed text with model usage, no tool-verified claim |
| Use calculate to compute 6*7 and verify result | Successful calculation receipt, 42, verified task |
| Create a Word report named report.docx on a fictional business | Real file preview/download, verify content by reopening Word |
| Create a formatted PDF or PowerPoint report with a table | Native output with headings/table; download and reopen |
| Create a multi-sheet XLSX with monthly sales and an editable line chart | Actual workbook with separate sheets and a native chart; reopen in Excel |
| Show an interactive invoice calculator for price and quantity | Editable controls; changing value recalculates; no server-side arbitrary script |
| Show a sortable sales table, a line chart and a local checklist | Filter/sort the table, view chart data, change fields, download form JSON |
| Preview a generated Word/PowerPoint table; edit one cell and save a revision | New version; original file unchanged, edited file reopened/verified |
| Create an assistant with instructions and a project; enable scoped memory | Persistent records; separate scopes |
| Queue two independent jobs, restart worker after safe stop | Durable state, independent execution, no silent replay of approved writes |
| Queue a write with approval enabled; decline | No artifact created; cancellation recorded |

For public research/browser and coding, configure actual trusted immutable OCI
images, a reviewed browser seccomp profile, Docker and `--research` per
[live research](live-research.md) and [sandbox engineering](sandbox-engineering.md).
Brave general search requires its API key; public HTTPS reading and Wikipedia
discovery are supported without it. Test with a versioned public source:
`https://raw.githubusercontent.com/microsoft/playwright/v1.66.0/utils/docker/seccomp_profile.json`.
Expect a real screenshot or preserved source, a verifiable excerpt and URL
rather than a guessed reference. For engineering, authorize a local Git
repository or a new source project; actual offline command runs require
approval. Download the patch rather than expect Floki to alter the original repo.

For hosted private staging, see [deployment](deployment.md). OAuth requires
registered apps and authorized test accounts; provider transport contract tests
are not live account acceptance tests. Google Drive create is a separately
consented explicit upload of a generated local artifact with its SHA-256 and
provider byte read-back; no browser account session, overwrite or sharing.

Run automated tests yourself:

```sh
python -m unittest discover -s neuroos_tests -v
neuroos doctor --require-model --require-docker --require-ui
```

The doctor exits nonzero when optional required runtimes are unavailable.
The five actual integration gates use CI or an explicitly provisioned local
environment. See [release readiness](release-readiness.md) for remaining limits.

### Extended acceptance scenarios

- Attach a short CSV under **Files, projects and tool permissions**, select
  **Interactive dashboard** as the required output and enable **Approve each
  file write**. Ask Floki to group a decimal column by a category. Verify
  that the proposed column names are correct before approval. Compare group
  totals against the input, filter rows in Preview and open the downloaded
  HTML offline.
- Choose **Deep research** and include URLs from two distinct public sites.
  Check the quoted passages, limitations, source assessments and downloaded
  report. Public authorization resets on the next request.
- Choose **New source project**, request a source file and then **Continue
  conversation**. Select the source copy and request another edit and an
  independent Git bundle. Review the exact approval and compare the branch
  contents against the original.
- The file check detects common English creation requests in the web composer.
  For ambiguous phrasing, set **Required output** explicitly. A file result
  needs a valid receipt for the matching creator and file extension. This
  checks delivery, not the accuracy of the contents. Explicit direct chat skips
  tools. Local worker decision calls can retry once after a service error,
  within quota, using a configured local model. Pinned and cloud models are
  never changed by the retry.
