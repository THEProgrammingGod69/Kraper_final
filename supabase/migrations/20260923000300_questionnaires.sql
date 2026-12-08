-- ============================================================================
-- Kraper :: 0003 — Questionnaire drafts (the 8-phase wizard, server-side)
-- ============================================================================
-- Replaces the Zustand localStorage persist as the source of truth, so a draft
-- survives a device change. Keep Zustand as the local cache; sync on phase change.
-- ============================================================================

create table if not exists public.questionnaires (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references public.profiles(id) on delete cascade,

  -- Promoted columns: the two fields every list view and search needs.
  title          text,                         -- defaults to research_topic
  domain         text,
  research_topic text,

  -- Everything else from the wizard lives here, keyed exactly as the Flask
  -- prompt builder expects: research_type, completion_status, problem_importance,
  -- key_contribution, specific_problem, objectives, approach_overview,
  -- system_workflow, algorithms, dataset_details, tools_used, key_results,
  -- quantitative_results, result_interpretation, related_approaches,
  -- comparison_baselines, current_limitations, future_work,
  -- architecture_details, formal_problem_def
  answers        jsonb not null default '{}'::jsonb,

  -- Author list as entered in Phase 1. Copied into paper_authors on generation.
  authors        jsonb not null default '[]'::jsonb,

  current_phase  smallint not null default 0,
  total_phases   smallint not null default 8,
  is_complete    boolean  not null default false,

  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),

  constraint questionnaires_answers_is_object check (jsonb_typeof(answers) = 'object'),
  constraint questionnaires_authors_is_array  check (jsonb_typeof(authors) = 'array'),
  constraint questionnaires_phase_in_range    check (current_phase >= 0 and current_phase <= total_phases)
);

comment on table public.questionnaires is
  'Server-side draft of the research questionnaire. One user can have many drafts.';
comment on column public.questionnaires.answers is
  'Free-form wizard answers. Keys must match the placeholders in rag_service/config/prompts.py.';

create index if not exists questionnaires_user_updated_idx
  on public.questionnaires (user_id, updated_at desc);

create index if not exists questionnaires_answers_gin
  on public.questionnaires using gin (answers jsonb_path_ops);

create trigger questionnaires_set_updated_at
  before update on public.questionnaires
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- RLS — owner only, all four verbs
-- ---------------------------------------------------------------------------
alter table public.questionnaires enable row level security;

drop policy if exists "owner selects questionnaires" on public.questionnaires;
create policy "owner selects questionnaires"
  on public.questionnaires for select
  to authenticated using (auth.uid() = user_id);

drop policy if exists "owner inserts questionnaires" on public.questionnaires;
create policy "owner inserts questionnaires"
  on public.questionnaires for insert
  to authenticated with check (auth.uid() = user_id);

drop policy if exists "owner updates questionnaires" on public.questionnaires;
create policy "owner updates questionnaires"
  on public.questionnaires for update
  to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "owner deletes questionnaires" on public.questionnaires;
create policy "owner deletes questionnaires"
  on public.questionnaires for delete
  to authenticated using (auth.uid() = user_id);
