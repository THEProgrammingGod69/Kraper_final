-- ============================================================================
-- Kraper :: seed data
-- ============================================================================
-- Run after the migrations. Safe to re-run.
-- ============================================================================

-- ---------------------------------------------------------------------------
-- Plan limits (-1 = unlimited)
-- ---------------------------------------------------------------------------
insert into public.plan_limits (
  tier, label,
  monthly_paper_generations, monthly_section_regenerations, monthly_conference_searches,
  max_saved_papers, max_authors_per_paper,
  allows_docx_export, allows_pdf_export, allows_latex_export
) values
  ('free',        'Free',        3,  20,  25,  5, 4, true, true, false),
  ('pro',         'Pro',        50, 500, 500, 100, 10, true, true, true),
  ('institution', 'Institution', -1,  -1,  -1,  -1, 25, true, true, true)
on conflict (tier) do update set
  label                         = excluded.label,
  monthly_paper_generations     = excluded.monthly_paper_generations,
  monthly_section_regenerations = excluded.monthly_section_regenerations,
  monthly_conference_searches   = excluded.monthly_conference_searches,
  max_saved_papers              = excluded.max_saved_papers,
  max_authors_per_paper         = excluded.max_authors_per_paper,
  allows_docx_export            = excluded.allows_docx_export,
  allows_pdf_export             = excluded.allows_pdf_export,
  allows_latex_export           = excluded.allows_latex_export;

-- ---------------------------------------------------------------------------
-- Conferences: intentionally not seeded.
-- ---------------------------------------------------------------------------
-- public.conferences is filled only by the real sources in
-- rag_service/core/conference_scraper.py (WikiCFP, OpenAlex, DBLP). Hardcoded
-- rows go stale and were removed in migration 20260924000100.

-- ---------------------------------------------------------------------------
-- Canonical section keys
-- ---------------------------------------------------------------------------
-- Reference only — the app creates paper_sections rows per paper. Keep this list
-- in sync with sections_to_generate in rag_service/core/rag_pipeline.py.
--
--   0  abstract                      Abstract
--   1  keywords                      Keywords
--   2  introduction                  I. INTRODUCTION
--   3  related_work                  II. RELATED WORK
--   4  problem_formulation           III. PROBLEM FORMULATION
--   5  methodology                   IV. METHODOLOGY
--   6  experimental_setup            V. EXPERIMENTAL SETUP
--   7  results_and_discussion        VI. RESULTS AND DISCUSSION
--   8  system_architecture           VII. SYSTEM ARCHITECTURE
--   9  limitations_and_future_scope  VIII. LIMITATIONS AND FUTURE SCOPE
--  10  conclusion                    IX. CONCLUSION
--  11  references                    REFERENCES
-- ---------------------------------------------------------------------------
