-- ============================================================================
-- Kraper :: Originality (plagiarism) reports
-- ============================================================================
-- Written by the Flask service (core/plagiarism.py) through
-- POST /papers/<id>/plagiarism. Each check appends a row; the newest row is
-- the current report. `report` holds the full JSON (per-section matches with
-- character offsets, sources, thresholds) so the UI can redraw it as checked.
-- ============================================================================

alter type public.generation_kind add value if not exists 'plagiarism_check';

create table if not exists public.plagiarism_reports (
  id               uuid primary key default gen_random_uuid(),
  paper_id         uuid not null references public.papers(id) on delete cascade,

  similarity       numeric(5,1) not null,   -- % of words matching a source (verbatim + paraphrase)
  flagged          numeric(5,1) not null,   -- % of words in uncited copies / paraphrases or unquoted copies
  checker_version  text not null,
  report           jsonb not null,

  created_at       timestamptz not null default now(),

  constraint plagiarism_reports_similarity_range check (similarity between 0 and 100),
  constraint plagiarism_reports_flagged_range    check (flagged between 0 and 100),
  constraint plagiarism_reports_report_is_object check (jsonb_typeof(report) = 'object')
);

comment on table public.plagiarism_reports is
  'Append-only originality reports for a paper. Newest row = current report.';

create index if not exists plagiarism_reports_paper_idx
  on public.plagiarism_reports (paper_id, created_at desc);

alter table public.plagiarism_reports enable row level security;

-- Readable by the paper's owner; only the service role writes.
drop policy if exists "owner selects plagiarism reports" on public.plagiarism_reports;
create policy "owner selects plagiarism reports" on public.plagiarism_reports for select
  to authenticated using (public.owns_paper(paper_id));

revoke insert, update, delete on public.plagiarism_reports from anon, authenticated;
grant all on public.plagiarism_reports to service_role;
