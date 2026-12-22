# PolicyDesk architecture

PolicyDesk has a local Python backend, a browser interface, and a persistent document index. The public demo shows what happens from import to retrieval using only fictional accounts and documents.

## Document ingestion

1. An employee signs in with a demo account. Uploads are assigned to that account. The demo administrator can manage document assignments from the library.
2. The backend validates supported inputs, extracts PDF text, and converts supported Word and Excel files into page-based snapshots. For spreadsheets it reads stored cell values. It treats scanned images as document pages and can use OCR when the local OCR dependency is available.
3. The index stores text and extracted table information with document and page identifiers. Chunked evidence and available vectors are saved in SQLite and reused across requests.
4. The library exposes indexing status and links to source pages only within the signed-in demo account’s document scope.

## Question to answer

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as Local FastAPI service
    participant S as Local index
    participant M as Optional answer model
    B->>A: Question and demo session
    A->>S: Search permitted documents
    S-->>A: Ranked passages and source pages
    alt Offline mode
        A-->>B: Cited evidence and source references
    else Generation enabled
        A->>M: Question and selected excerpts
        M-->>A: Answer deltas
        A-->>B: Streamed text and page citations
    end
    B->>A: Open a cited document page
    A->>A: Recheck the document assignment
    A-->>B: Source page if permitted
```

Retrieval ranks the permitted content before building context. Offline mode displays relevant source text with citations. In a configured generation mode, the model writes an answer from selected text. Citation identifiers are checked against the retrieved results. Check the cited page if a policy condition or value is ambiguous.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `POLICYDESK_PROVIDER` | `offline` | Use `offline`, `ollama`, or `openai` for answers. |
| `POLICYDESK_SEED_DEMO` | `true` | Seed the included synthetic documents into a fresh local index. |
| `POLICYDESK_DATA_DIR` | `data/` | Override the directory for SQLite and uploaded files. |
| `POLICYDESK_EMBED_PROVIDER` | `offline` | Use keyword search alone or add local vectors with `ollama` or `onnx`. |
| `OPENAI_API_KEY` | Empty | Server-side credential used only for OpenAI generation. |
| `OPENAI_MODEL` | Empty | A model ID available to your OpenAI API project. |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Address of a local Ollama process. |
| `OLLAMA_MODEL` | `qwen2.5:3b` | An installed Ollama generation model. |
| `POLICYDESK_VOICE` | `false` | Enable the microphone and local transcription. |
| `POLICYDESK_WHISPER_MODEL` | `small` | Model used for local Faster Whisper transcription. |

For Ollama, set `POLICYDESK_PROVIDER=ollama` and install the model configured in `OLLAMA_MODEL`. The backend uses the locally running Ollama service.

For semantic search with Ollama, set `POLICYDESK_EMBED_PROVIDER=ollama` and install `bge-m3` or specify an installed embedding model with `EMBED_MODEL`. To run BGE-M3 directly, install `requirements-embeddings.txt`, run `python -c "from policy_embeddings import prepare_assets; prepare_assets()"` once, then set `POLICYDESK_EMBED_PROVIDER=onnx`. Use a fresh local index when switching embedding models.

For OpenAI, set `POLICYDESK_PROVIDER=openai`, `OPENAI_MODEL`, and `OPENAI_API_KEY` on the machine serving the backend. Confirm cloud use for the query in the browser. This mode sends the question, selected document excerpts, and their source labels to the configured model. The key is used by the backend to authenticate to OpenAI and stays out of the browser and repository. The search index and document files remain local.

For voice, install `requirements-voice.txt`, run `python -c "from voice_transcription import prepare_voice_models; prepare_voice_models()"` to prepare the models, set `POLICYDESK_VOICE=true`, and allow microphone access for the local browser page. Transcription runs on the workstation, and the text stays editable before submission.

## Where data lives

| Data | Location or destination |
| --- | --- |
| PDFs, normalized snapshots, extracted chunks, indexes | Local data directory |
| Demo session | Browser session cookie and the local service |
| Microphone recording | Local browser to local transcription service, when enabled |
| API credential | Local backend environment, when configured |
| Selected question and excerpts | Local backend in offline and local generation modes. The configured external provider receives these only for enabled and confirmed cloud requests. |

The demo binds to loopback and uses synthetic sign-in. Real organizational deployment requires verified identities, a permission source, operational monitoring, and an approved document connector. Optional dependencies remain subject to their upstream terms, including [PyMuPDF licensing](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright).
