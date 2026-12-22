<div align="center">

# PolicyDesk

**A local-first assistant for searching policy documents and checking the original sources.**

Python · FastAPI · SQLite · Browser UI · Page-level citations

[Try the live demo](https://smriti2303.github.io/PolicyDesk/) · [Quick start](#quick-start) · [Architecture](docs/architecture.md)

</div>

![PolicyDesk running with fictional documents and an open chat panel](docs/images/policydesk-overview.png)

## What it can do

| Feature | What you can try |
| --- | --- |
| Document questions | Ask about an allowance, deadline, or procedure. Expand a citation to see the supporting passage and open the source page. |
| Account-scoped search | Switch between fictional accounts. Each can search and open its assigned documents. |
| Local library | Upload PDF, Word (`.docx`), Excel (`.xls`, `.xlsx`), or a scanned image. Extracted text, chunks, and the search index are saved locally. |
| Table-aware extraction | Search tabular results and check limits and units against the cited source. |
| Answer modes | Start with offline search and cited excerpts. Optional Ollama or OpenAI modes generate a framed answer and stream it to the chat. |
| Voice input | Enable optional local transcription and edit the transcript before sending a question. |

<table>
<tr>
<td width="50%"><strong>From question to source</strong><br><img src="docs/images/grounded-answer.png" alt="PolicyDesk answering a fictional leave question with an expandable page citation"></td>
<td width="50%"><strong>A searchable document library</strong><br><img src="docs/images/document-library.png" alt="PolicyDesk showing searchable sample documents for a fictional employee"></td>
</tr>
</table>

All screenshots show the running local demo with fictional documents and accounts. See [a question answered from a table](docs/images/table-evidence.png) for a third example.

The [live browser demo](https://smriti2303.github.io/PolicyDesk/) lets you ask questions, switch fictional accounts, and open cited source pages. The full Python app below adds local document uploads, indexing, and optional model and microphone support.

## Engineering review: grounded and access-scoped retrieval

1. Ask a question in the public demo and expand the cited source. Check that the displayed passage supports the answer rather than judging response fluency alone.
2. Switch between fictional accounts and repeat the question; compare which assigned sources are accessible.
3. Use the local Python application for file ingestion and optional model generation. Review the [architecture and data boundaries](docs/architecture.md) and run `python -m pytest -q` to exercise citation, table retrieval and account-access examples.

The design separates extraction and indexing, account-scoped ranking, and answer generation. The default offline mode does not require a hosted model; optional outbound generation is explicitly configured.

## Quick start

Use Python 3.11 or 3.12 from the project folder. The default demo needs no API key or model download.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8511
```

On macOS or Linux, use `python3 -m venv .venv` and `.venv/bin/python` for the install and launch commands.

1. Open [PolicyDesk locally](http://127.0.0.1:8511) and select a fictional employee.
2. Open the chat and ask **How many days of annual leave are available?** Then expand a source citation.
3. Ask **What is the learning allowance?** under each employee account and compare the sources.
4. Try **What is the nightly lodging limit?** to search for a cell in the fictional travel table.

For an empty library, set `POLICYDESK_SEED_DEMO=false` before starting on a fresh data directory. See the [configuration guide](docs/architecture.md#configuration) for model and microphone setup.

To add the optional Chrome launcher, open `chrome://extensions`, enable **Developer mode**, and choose **Load unpacked** → `browser_extension`. With PolicyDesk running, its toolbar button opens the local app.

Run `python -m pytest -q` from the activated virtual environment to verify citation, table retrieval, and account-access examples locally.

## How it works

```mermaid
flowchart LR
    A[Source files] --> B[Text and table extraction]
    B --> C[Local chunks and search index]
    D[Question] --> E[Account permissions]
    C --> F[Rank authorized passages]
    E --> F
    F --> G[Cited excerpts or optional model stream]
    G --> H[Answer and source pages]
```

FastAPI handles the browser API. SQLite persists the document catalog, assignments, and indexed chunks. PyMuPDF renders and extracts documents. The retrieval layer can use keyword ranking and optional local vectors.

## Privacy and scope

This repository is a standalone portfolio edition. It uses sample accounts to demonstrate access checks and runs on loopback. A deployment for real employees would need an identity provider and organization-specific access rules.

The optional OpenAI mode requires server-side configuration and confirmation in the chat. It sends the question and the selected source excerpts to generate an answer. Keep `OPENAI_API_KEY` in your local environment or an ignored `.env`. The sample configuration contains placeholders only.

See [Architecture and configuration](docs/architecture.md) for data boundaries, optional components, and the distinctions between demo and production integration.

---

Built by [Smriti Mahajan](https://github.com/Smriti2303).
