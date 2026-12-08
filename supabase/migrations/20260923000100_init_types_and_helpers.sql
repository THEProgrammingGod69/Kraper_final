-- ============================================================================
-- Kraper :: 0001 — Extensions, enum types, shared helpers
-- ============================================================================
-- Run order matters. Every later migration depends on the types defined here.
-- ============================================================================

create extension if not exists "pgcrypto";      -- gen_random_uuid()
create extension if not exists "pg_trgm";       -- fuzzy search on titles/venues

-- ---------------------------------------------------------------------------
-- Enum types
-- ---------------------------------------------------------------------------
do $$ begin
  create type public.subscription_tier as enum ('free', 'pro', 'institution');
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.paper_status as enum (
    'draft',        -- questionnaire done, nothing generated yet
    'generating',   -- backend is mid-run
    'generated',    -- all sections produced
    'editing',      -- user has manually edited at least one section
    'submitted',    -- sent to a venue
    'published',
    'archived'
  );
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.section_status as enum (
    'pending', 'generating', 'generated', 'edited', 'failed'
  );
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.formatting_mode as enum ('IEEE', 'SPRINGER', 'ACM', 'ELSEVIER');
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.generation_kind as enum (
    'full_paper', 'section', 'conference_search', 'idea_analysis', 'reference_lookup'
  );
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.version_source as enum (
    'generation', 'regeneration', 'manual_edit', 'latex_recompile', 'import'
  );
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.reference_source as enum (
    'faiss_corpus',      -- pulled from the ingested PDF corpus (trustworthy)
    'openalex',
    'crossref',
    'semantic_scholar',
    'manual',            -- user typed it
    'llm_generated'      -- model invented it — NEVER trust without verification
  );
exception when duplicate_object then null; end $$;

do $$ begin
  create type public.submission_status as enum (
    'bookmarked', 'preparing', 'submitted', 'under_review', 'accepted', 'rejected', 'withdrawn'
  );
exception when duplicate_object then null; end $$;

-- ---------------------------------------------------------------------------
-- Shared trigger: keep updated_at honest
-- ---------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

comment on function public.set_updated_at is
  'BEFORE UPDATE trigger. Stamps updated_at so clients cannot spoof it.';
