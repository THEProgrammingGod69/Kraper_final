# Kraper

A research paper assistant built on two models. **Model I** drafts a complete IEEE paper from your notes, grounded in a corpus of 82 landmark papers. **Model II** then finds every sentence that sits too close to a source and rewrites it, checking each rewrite before it is accepted, until the detector lets the paper go.

[Video prototype](https://drive.google.com/file/d/1Kp19ZJYyGT1bmJ_jltMo4DgBcBKUb6im/view?usp=sharing) · [Pitch deck](https://www.canva.com/design/DAHABce4mag/8UNFyXMu17nuVv95FoYi4A/edit)

## How it works

```mermaid
flowchart LR
    U[Your notes] --> E[Brief expansion]
    E --> M1[Model I: generator<br/>Llama 3.1 8B + FAISS RAG]
    M1 --> R[References<br/>OpenAlex / Crossref]
    R --> D{Detector<br/>exact · semantic · cross-encoder}
    D -- flagged sentences --> M2[Model II: rewriter<br/>3 candidates each]
    M2 --> V[Verifier]
    V -- accepted --> D
    V -- rejected twice --> H[Left for you, with the reason]
    D -- "≤ 2% flagged or 2 rounds" --> P[Paper workspace]
```

**Model I** writes the paper one section at a time (`rag_service/core/generation.py`). Each section prompt is given the five closest passages from the FAISS index, then citations are resolved against OpenAlex and Crossref.

**Model II** (`rag_service/core/deplagiarizer.py`) runs this loop:

1. **Detect.** The plagiarism checker (`core/plagiarism.py`) compares every sentence against the corpus and the cited literature. It labels each match as copied, close paraphrase, cited paraphrase or quoted.
2. **Plan.** Sentences that are copied without a citation, or paraphrased too closely, become targets. Quotes and properly cited paraphrases are left alone.
3. **Rewrite.** The rewriter LLM proposes three rewrites per target, as JSON. It sees the source passage so it knows what to move away from.
4. **Verify.** A candidate is accepted only if all of these hold:
   - it keeps every citation, number and formula;
   - its meaning stays within 0.72 cosine of the original (0.80 preferred);
   - it shares at most 5 consecutive words with the source;
   - the detector no longer reads it as a paraphrase of any source.

   If every candidate fails, the step retries once with the reasons spelled out.
5. **Re-check** the whole paper, up to `DEPLAG_MAX_ROUNDS` times, until at most `DEPLAG_TARGET_FLAGGED`% of words are flagged.

Model II runs automatically after generation, and again on demand from the paper workspace. Every change is logged: before and after text, scores, and why anything was left unresolved.

## Repository

| Path | What it is |
|---|---|
| `rag_service/` | Flask API: generation (SSE), Model II, detector, library, LaTeX export, conference finder |
| `rag_service/core/deplagiarizer.py` | Model II: plan → rewrite → verify loop |
| `rag_service/core/plagiarism.py` | The detector (checker `plagiarism-2`) |
| `rag_service/core/local_store.py` | Guest-mode storage (JSON on disk), same API as `db_supabase.py` |
| `rag_service/core/mock_llm.py` | Offline generator and paraphraser for demos and tests (`LLM_PROVIDER=mock`) |
| `rag_service/eval/pipeline_smoke_test.py` | End-to-end test of both models through the API |
| `frontend/` | Next.js 16 static export: landing page, studio, paper workspace, library, conferences |
| `supabase/migrations/` | Schema, for running with accounts instead of guest mode |
| `render.yaml` | One-click Render deployment |

## Run it locally

You need Python 3.11+ and Node 20+.

```bash
# API
cd rag_service
python -m venv venv
venv\Scripts\activate            # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env             # set FASTROUTER_API_KEY, or LLM_PROVIDER=mock to try it offline
python app.py                    # http://localhost:5002

# Frontend (second terminal)
cd frontend
npm install
npm run dev                      # http://localhost:3001
```

Run the end-to-end test with `python eval/pipeline_smoke_test.py` from `rag_service/`. It uses the mock models and needs no key.

## Deploy on Render

`render.yaml` defines a single free web service. It builds the frontend as a static export and serves it from Flask, so the whole app lives at one URL.

1. Push this folder to a GitHub repository.
2. Open `https://render.com/deploy?repo=<your-repo-url>`, for example `https://render.com/deploy?repo=https://github.com/THEProgrammingGod69/Kraper`.
3. Fill in `FASTROUTER_API_KEY` and leave the other prompts blank. Click **Apply**.
4. The first build takes about 5 to 8 minutes. The app is then at `https://kraper.onrender.com`, or with a suffix if that name is taken.

Optional settings:

- **`DEPLAG_MODEL`**: a larger model for Model II, which gives better rewrites. You can also use `DEPLAG_PROVIDER` + `DEPLAG_API_KEY` to run Model II on another provider.
- **`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`**: accounts and permanent storage. Without them the app runs in guest mode, and Render's free disk is wiped on every restart.
- **`OPENALEX_API_KEY`, `CONTACT_EMAIL`**: more reliable reference lookups.

The free plan sleeps after 15 idle minutes. The first visit after that takes about a minute while the server wakes.

## Team

Arnav Sirse · Arya Ambekar

MIT License.
