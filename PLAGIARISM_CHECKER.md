# Plagiarism Checker: Architecture

Kraper checks each generated paper against its own corpus of 82 research papers (`rag_service/data/pdfs/`). It uses no outside service, and no LLM decides whether text is plagiarised. No model is trained either: every step is an exact algorithm or a pretrained model running on CPU (ONNX, no PyTorch).

There are two parts:

| Part | Status | Code |
|---|---|---|
| **Corpus sentence index**: every corpus sentence, with its paper and page, searchable by exact phrase and by meaning | Built (Phase 1) | `rag_service/core/corpus_index.py` |
| **Checker**: runs a paper's sections against the corpus and produces the report the app shows | In use (version `plagiarism-2`); its engine moves onto the sentence index in Phase 2 | `rag_service/core/plagiarism.py` |

```
                    BUILD (once per deploy)                                CHECK (per paper)

 data/pdfs/*.pdf ──► read pages (pypdf) ──► repair old TeX pages      paper sections (Supabase)
                     normalise text          drop headers, maths,              │
                                             reference list                    ▼
                                │                                     split into sentences
                                ▼                                              │
                       sentences + page no.                ┌──────────────────┼───────────────────┐
                       2- and 3-sentence windows           ▼                  ▼                   ▼
                                │                    exact layer         meaning layer        rerank layer
              ┌─────────────────┴──────────────┐     shared 6-grams      MiniLM cosine        paraphrase
              ▼                                ▼     (containment)       (FAISS, top 5)       cross-encoder
      6-gram inverted index            MiniLM embeddings   └──────────────────┼───────────────────┘
      + document frequency             (FAISS inner product)                  ▼
              └──────────── data/plagiarism_index/ ─────────►     label + citation check ──► report
                                                                                              │
                                                       POST /papers/<id>/plagiarism ◄─────────┘
                                                       saved to plagiarism_reports, shown in the Originality tab
```

---

## 1. Corpus sentence index (build)

**Command** (from `rag_service/`): `python core/plagiarism.py build-index [--force]`
**Output:** `data/plagiarism_index/`. It is not committed (see `.gitignore`); Render builds it during deploy (see `render.yaml`).

### Step 1: Read the PDFs
Each page's text is extracted with `pypdf`, the same library `core/ingest.py` uses for retrieval.

### Step 2: Normalise the text
These steps are applied to the corpus here and to the paper being checked, so both sides compare equal:
- **Unicode NFKC**: ligatures (`ﬁ` → `fi`) and full-width letters become plain letters.
- **Invisible characters removed**: zero-width spaces and joiners, soft hyphens, byte-order marks.
- **Look-alike letters mapped to Latin**: Cyrillic and Greek letters drawn like Latin ones (`а е о р с` …) are replaced, but only inside words that also contain Latin letters, or in words made entirely of look-alikes. A lone `α` in a formula stays as it is.

### Step 3: Repair old TeX PDFs
Papers typeset with old TeX fonts come out of `pypdf` damaged in three ways:

| Damage | Example | Repair |
|---|---|---|
| Words split at letter-spacing gaps | `Lab eled`, `b y` | Rejoined |
| Missing ligatures | `classi/cation`, or a raw control code | `fi`, `ffi`, `fl`… restored |
| Letters printed as coded glyph names | `/D8/CW/CT` | Decoded arithmetically: `(first letter − 'A') × 36 + second character` gives the character, so `/D8/CW/CT` = "the" |

A page is treated as broken when it has many glyph codes or slash artefacts, or when more than 20% of its words are 1–2-letter fragments. Only broken pages are repaired; 174 of them, across about 35 papers, almost all in the older ones.

Rejoining uses a word-frequency list built from the clean pages of the whole corpus. For each line it picks the most probable split into words (a unigram model), so `Lab eled` → `Labeled`, `methodsaswell` → `methods as well` and `classication` → `classification`. A few names stay split.

### Step 4: Remove what is not prose

| Removed | How it is detected |
|---|---|
| Running headers and footers | The same line (digits ignored) in the top or bottom 3 lines of at least 30% of pages, and at least 3 pages |
| Page numbers | Lines like `7`, `Page 7 of 12`, `- 7 -` |
| arXiv side stamps | Lines starting `arXiv:1234.5678` |
| Maths | Lines with under 50% letters, or 3+ maths symbols and under 4 words |
| Reference list | From the last `References` / `Bibliography` heading in the last two-thirds of the paper up to an `Appendix` heading, or the end |

Hyphenated line breaks (`exam-` / `ple`) are rejoined.

### Step 5: Split into sentences
- The splitter does not break after `et al.`, `e.g.`, `i.e.`, `Fig.`, `Eq.`, `vs.` and similar abbreviations, or after initials (`J. Smith`).
- Each sentence keeps its page number.
- Fragments under 4 words, or under 60% letters, are dropped.
- "Sentences" over 60 words (glued tables or lists) are cut into 40-word pieces.
- Windows of **2 and 3 consecutive sentences** from the same paper are added. A paraphrase often merges or splits sentences, so a window can match where a single sentence would not.

### Step 6: Build the exact-match index (6-grams)
1. Each sentence becomes a list of **content tokens**:
   - Lowercased, with punctuation and `[n]` citation markers removed.
   - English stopwords removed.
   - Domain terms from `config/plagiarism_terms.py` removed (model names, datasets, metrics such as BERT, LSTM, ImageNet, BLEU, F1). Every paper in a field shares these, so they say nothing about copying.
   - Each word reduced by a **rule-based lemmatiser** that strips inflections only (`computes`, `computed`, `computing` → `comput`), plus a list of irregular forms.
2. Every run of 6 consecutive tokens is hashed (64-bit blake2b) into a **6-gram**.
3. An inverted index is saved: sorted 6-gram hashes → the sentence IDs that contain them.
4. For each 6-gram, the number of distinct papers containing it (its **document frequency**) is saved. A 6-gram found in 5 or more papers (`PLAGIARISM_COMMON_DF`) counts as a common phrase and is ignored when checking.

Why a rule-based lemmatiser: spaCy adds about 15 MB of model plus its own runtime on a 512 MB server and is much slower, and NLTK's WordNet needs a data download and part-of-speech tags. For matching, all that matters is that both sides map inflected forms to the same key. Derived words such as "classifier" and "classification" are deliberately left distinct.

### Step 7: Build the meaning index (embeddings)
- Every sentence and window is embedded with **all-MiniLM-L6-v2** (384 dimensions, through `fastembed`/ONNX), the same model the retriever uses (`core/embeddings.py`).
- The vectors are L2-normalised and saved once, in `embeddings.npy`.
- At startup they are loaded into a **FAISS `IndexFlatIP`**: on normalised vectors, inner product equals cosine similarity.
- Texts are embedded shortest first, in batches of 32, so each batch pads little and memory stays low.

### Step 8: Save, and skip unchanged rebuilds
`manifest.json` records:
- A **corpus hash**: the SHA-256 of every PDF's name, size and content, plus `titles.json`. It uses content rather than modification times because a git checkout on Render resets file times.
- The **build config**: index format, n-gram size, window sizes, embedding model, and a hash of the stopword, domain-term and lemmatiser lists.
- Build statistics.

When neither hash has changed, `build-index` exits in about 1 second without rebuilding. Files are written to a temporary folder first, so a failed build never leaves a half-written index.

### Index files

| File | Contents |
|---|---|
| `manifest.json` | Corpus hash, build config, statistics |
| `sentences.json` | Papers `[{file, title}]` and sentences `[paper, page, sentence_idx, text]` |
| `units.npz` | Each embedding unit's first sentence and length (1, 2 or 3) |
| `ngrams.npz` | 6-gram hashes, offsets, postings (sentence IDs), document frequency |
| `embeddings.npy` | float32 unit vectors, one per sentence or window |

### Build numbers (82 PDFs)

| | |
|---|---|
| Sentences | 23,145 |
| Windows | 46,044 (23,063 of 2 sentences, 22,981 of 3) |
| Unique 6-grams | 206,035; only 10 are common (in 5 or more papers) |
| Lines removed | 11,457 reference-list, 11,042 maths, 2,183 page numbers, 590 headers and footers |
| Pages repaired | 174 |
| On disk | 110 MB |
| RAM once loaded | 115 MB; loads in 0.1–0.2 s |
| Build time (laptop CPU) | 10.3 min: 44 s text, 1 s 6-grams, 9.5 min embeddings |
| Build peak RAM | 1.03 GB |

---

## 2. Checker (per paper)

### Request flow
1. In the **Originality** tab of the paper workspace, the user presses *Run check* (`frontend/components/studio/OriginalityReport.tsx`).
2. The frontend calls `POST /papers/<paper_id>/plagiarism` (`frontend/lib/api/client.ts`, `paperApi.checkPlagiarism`).
3. In `rag_service/app.py`, the server:
   1. Checks that the user is logged in (`@require_auth`) and that `paper_id` is a UUID.
   2. Loads the paper with `db.load_paper_bundle(user, paper)`. It returns the same 404 whether the paper does not exist or belongs to someone else.
   3. Returns 400 if the paper has no text to check.
4. The checker runs on every section except References and Keywords.
5. The report is saved to `plagiarism_reports` and returned. If saving fails, the report is still returned, with a note.
6. `GET /papers/<paper_id>/plagiarism` returns the latest saved report, or 404 if there is none.

### Detection steps
For each sentence of the paper:

1. **Normalise** the sentence exactly as in build step 2, so look-alike letters and invisible characters are undone.
2. **Skip** quoted text, sentences under 8 tokens, equations and captions, and count each kind skipped.
3. **Exact layer**:
   - Take the sentence's 6-grams, dropping common ones.
   - Look up which corpus sentences share them.
   - Compute **containment** = shared 6-grams ÷ the sentence's 6-grams.
4. **Meaning layer**: embed the sentence and take the **top 5** corpus sentences or windows by cosine similarity from FAISS.
5. **Rerank layer**: the paraphrase cross-encoder `cross-encoder/quora-distilroberta-base` (quantised ONNX, ~80 MB) reads the sentence together with each candidate and returns the probability that they say the same thing.
   - fastembed's built-in rerankers are search-relevance models (MS MARCO style), so this paraphrase model is registered as a custom model.
   - It is torch-free, and `PLAGIARISM_CROSS_ENCODER=none` turns it off.
6. **Label**:

   | Label | Rule |
   |---|---|
   | COPIED | containment ≥ 0.5 |
   | PARAPHRASED | cosine ≥ 0.85, or cross-encoder ≥ 0.5 with cosine ≥ 0.70 |
   | REVIEW | cosine 0.75–0.85 |
   | CLEAN | anything else |

7. **Citation check**:
   - `[n]` markers are read from the sentence and mapped through the paper's reference list (`paper_references`, built by `core/citations.py`).
   - A sentence counts as citing a corpus paper when the reference's DOI matches, or its title matches the paper's verified record in `data/pdfs/corpus_references.json`.
   - Severity follows from that:

   | Finding | Severity |
   |---|---|
   | Uncited copy | high |
   | Uncited paraphrase | medium |
   | Cited copy (needs quotation marks) or cited paraphrase | low |
   | Quoted text | not flagged |

8. **Report**:
   - Overall similarity: flagged words ÷ checked words.
   - Breakdowns per section and per source paper.
   - Each finding with its section, label, severity, scores, the source paper, page and sentence, and character offsets so the UI can highlight the shared text.

The checker in use today (`plagiarism-2`) already does steps 3–5 and 7. It runs on the 1000-character retrieval chunks, using 8-word winnowed fingerprints with difflib span alignment instead of sentence 6-grams. Phase 2 moves it onto the sentence index above. That change adds the look-alike-letter cleanup, the 6-gram exact layer and source sentences with page numbers, and later passage detection.

### Storage
`supabase/migrations/20261203000100_plagiarism_reports.sql` creates the table `plagiarism_reports`:

| Column | Holds |
|---|---|
| `id` | Report ID |
| `paper_id` | The paper checked |
| `similarity` | Overall similarity |
| `flagged` | Share of the paper flagged |
| `checker_version` | Which checker produced the report |
| `report` | The full report (jsonb) |
| `created_at` | When the check ran |

- **Reading:** row-level security lets only the paper's owner read a report.
- **Writing:** the client roles have no write access; only the server writes.

Each check is also logged as a `plagiarism_check` generation event.

---

## 3. Test: sample paper with planted plagiarism

**Command** (from `rag_service/`): `python eval/sample_paper_test.py`. It runs offline. The placeholder environment variables (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `FASTROUTER_API_KEY`) only need to exist; no service is called.

The sample is a 656-word paper on complaint triage with 31 labelled sentences:

| Kind | Count | Expected |
|---|---|---|
| Copied word for word (one cited, three in a row from one paper) | 7 | COPIED |
| Copy disguised with Cyrillic letters and a zero-width space | 1 | COPIED |
| Light edit: synonyms, reordering (one cited) | 4 | PARAPHRASED |
| Heavy rewrite of one source sentence | 3 | PARAPHRASED or REVIEW |
| Stock academic phrase | 4 | CLEAN |
| Original sentence | 11 | CLEAN |
| Direct quotation | 1 | skipped |

**Results** (positives are the 15 planted copies; negatives are the 15 stock and original sentences):

| Detector | Precision | Recall | F1 | Word for word | Disguised | Light | Heavy | False alarms |
|---|---|---|---|---|---|---|---|---|
| Checker in use (`plagiarism-2`) | 0.92 | 0.73 | 0.81 | 7/7 | 0/1 | 4/4 | 0/3 | 1/15 |
| Sentence index, 6-grams only | 1.00 | 0.53 | 0.70 | 7/7 | 1/1 | 0/4 | 0/3 | 0/15 |
| Sentence index, embeddings only | 0.92 | 0.80 | 0.86 | 7/7 | 1/1 | 4/4 | 0/3 | 1/15 |
| Sentence index, both layers | 0.92 | 0.80 | 0.86 | 7/7 | 1/1 | 4/4 | 0/3 | 1/15 |
| Sentence index, both layers + reranker | 0.92 | 0.80 | 0.86 | 7/7 | 1/1 | 4/4 | 0/3 | 1/15 |

What the results show:
- **Source attribution is right** for every one of the 15 planted copies, including the 3 that were missed.
- **Citations:**
  - The cited copy was marked *needs quotes*.
  - The cited light edit was marked *cited paraphrase*.
  - The quotation was not flagged.
- **The disguised copy** is caught only by the sentence index, because the checker in use has no look-alike-letter cleanup.
- **Heavy rewrites are missed by every detector.** Cosine reached only 0.68–0.74 and the cross-encoder 0.20 or less, even though the right paper ranked first each time.
- **The one false alarm** is "The rest of this paper is organized as follows.", which appears word for word in one corpus paper. It is too short to form a 6-gram, so the common-phrase filter cannot see it.
- **The reranker changed nothing** on this sample: the light edits already scored 0.94 or higher on cosine alone.
- **Speed:** the checker in use took 4.4 s for the whole paper. The sentence-index prototype took about 300 ms per sentence, mostly the cross-encoder reading 5 candidates one sentence at a time.
- **Overall similarity:** the checker in use reported 47.1%; about 45% of the paper's words are planted copies.

This is a small check written by hand, not a benchmark. Phase 5 adds the labelled evaluation set, the ablation study, threshold sweeps and the PAN corpus metrics.

---

## 4. Configuration

| Setting (`rag_service/.env`) | Default | Purpose |
|---|---|---|
| `PLAGIARISM_INDEX_PATH` | `data/plagiarism_index` | Where the sentence index lives |
| `PLAGIARISM_COMMON_DF` | `5` | A 6-gram in this many papers is a common phrase |
| `PLAGIARISM_CROSS_ENCODER` | `cross-encoder/quora-distilroberta-base` | Paraphrase model; `none` turns it off |
| `PLAGIARISM_CROSS_ENCODER_FILE` | `onnx/model_quint8_avx2.onnx` | Quantised model file |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Shared with retrieval; changing it rebuilds the index |

Domain terms the exact layer ignores: `rag_service/config/plagiarism_terms.py`. Editing it triggers a rebuild.

## 5. Commands (from `rag_service/`)

| Command | Does |
|---|---|
| `python core/plagiarism.py build-index [--force]` | Builds the sentence index, or exits in about 1 s if the corpus is unchanged |
| `python core/plagiarism.py download` | Fetches the embedding model and the cross-encoder (Render build step) |
| `python core/plagiarism.py check FILE.txt` | Checks a text file with the checker in use |
| `python core/plagiarism.py calibrate` | Scores `data/plagiarism_calibration.jsonl` (paraphrase thresholds) |
| `python eval/sample_paper_test.py` | Runs the sample-paper test above |

Render build command (`render.yaml`):
`pip install -r requirements.txt && python core/embeddings.py && python core/plagiarism.py download && python core/plagiarism.py build-index`

## 6. Open items
- **Phase 2:** move the checker in use onto the sentence index. The route, table and Originality tab stay as they are. Phase 2 also adds:
  - A rule for short stock sentences.
  - Merging 3 or more consecutive flagged sentences from one source into a PASSAGE, with Smith-Waterman alignment to detect copied structure.
  - The optional LLM judge for REVIEW sentences.
- **Heavy rewrites** are the main gap: no layer catches them. Candidates are a REVIEW band lowered toward 0.65 with the LLM judge deciding, or fine-tuning the paraphrase model on generated pairs.
- **Build memory** peaks at about 1 GB, above the 512 MB of Render's free plan; it is not yet known whether Render's build step has the same limit. If it does, either build the index in streams or prebuild it and download it during deploy.
