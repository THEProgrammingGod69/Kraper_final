-- ============================================================================
-- Kraper :: 0004 — Papers, authors, sections, version history
-- ============================================================================

-- ---------------------------------------------------------------------------
-- papers
-- ---------------------------------------------------------------------------
create table if not exists public.papers (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references public.profiles(id) on delete cascade,
  questionnaire_id uuid references public.questionnaires(id) on delete set null,

  title            text not null default 'Untitled Paper',
  domain           text,
  research_topic   text,
  abstract         text,                       -- denormalized copy for list views
  keywords         text[] not null default '{}',

  formatting_mode  public.formatting_mode not null default 'IEEE',
  status           public.paper_status    not null default 'draft',

  -- { model_used, provider, retrieved_chunks, sources[], processing_time_ms }
  generation_metadata jsonb not null default '{}'::jsonb,

  last_generated_at timestamptz,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),

  constraint papers_metadata_is_object check (jsonb_typeof(generation_metadata) = 'object')
);

comment on table public.papers is
  'One generated research paper. Section text lives in paper_sections, not here.';

create index if not exists papers_user_updated_idx on public.papers (user_id, updated_at desc);
create index if not exists papers_user_status_idx  on public.papers (user_id, status);
create index if not exists papers_title_trgm_idx   on public.papers using gin (title gin_trgm_ops);

create trigger papers_set_updated_at
  before update on public.papers
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- paper_authors — ordered, because IEEE front matter depends on author order
-- ---------------------------------------------------------------------------
create table if not exists public.paper_authors (
  id               uuid primary key default gen_random_uuid(),
  paper_id         uuid not null references public.papers(id) on delete cascade,
  position         smallint not null,
  name             text not null,
  email            text,
  department       text,
  institution      text,
  orcid            text,
  is_corresponding boolean not null default false,
  created_at       timestamptz not null default now(),

  unique (paper_id, position),
  constraint paper_authors_position_positive check (position >= 0)
);

create index if not exists paper_authors_paper_idx on public.paper_authors (paper_id, position);

-- ---------------------------------------------------------------------------
-- paper_sections — one row per section, so a single section can be regenerated
-- ---------------------------------------------------------------------------
create table if not exists public.paper_sections (
  id                uuid primary key default gen_random_uuid(),
  paper_id          uuid not null references public.papers(id) on delete cascade,

  -- Stable machine key, e.g. 'abstract', 'related_work', 'results_and_discussion'.
  section_key       text not null,
  -- What the reader sees, e.g. 'IV. METHODOLOGY'. Editable.
  heading           text not null,
  display_order     smallint not null,

  content           text,                      -- markdown/plain body
  latex_content     text,                      -- rendered LaTeX for the Monaco editor
  status            public.section_status not null default 'pending',

  word_count        integer generated always as (
                      case when content is null or content = '' then 0
                           else array_length(regexp_split_to_array(trim(content), '\s+'), 1)
                      end
                    ) stored,

  -- Per-section provenance. Lets you show "this section came from Llama-3 at 14:02".
  generated_by_model text,
  generated_by_provider text,
  tokens_used       integer,
  generation_error  text,

  current_version   integer not null default 0,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),

  unique (paper_id, section_key),
  unique (paper_id, display_order) deferrable initially deferred,
  constraint paper_sections_key_slug check (section_key ~ '^[a-z0-9_]+$')
);

comment on column public.paper_sections.section_key is
  'Slug matching the Flask generator, e.g. abstract, keywords, introduction, related_work, '
  'problem_formulation, methodology, experimental_setup, results_and_discussion, '
  'system_architecture, limitations_and_future_scope, conclusion, references.';

create index if not exists paper_sections_paper_order_idx
  on public.paper_sections (paper_id, display_order);

create trigger paper_sections_set_updated_at
  before update on public.paper_sections
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- paper_versions — append-only history
-- ---------------------------------------------------------------------------
create table if not exists public.paper_versions (
  id             uuid primary key default gen_random_uuid(),
  paper_id       uuid not null references public.papers(id) on delete cascade,
  -- NULL section_id = a whole-paper snapshot (e.g. after a full regeneration).
  section_id     uuid references public.paper_sections(id) on delete cascade,
  version_number integer not null,
  content        text,
  snapshot       jsonb,                        -- used for whole-paper snapshots
  source         public.version_source not null default 'generation',
  created_by     uuid references public.profiles(id) on delete set null,
  created_at     timestamptz not null default now(),

  unique (paper_id, section_id, version_number)
);

comment on table public.paper_versions is
  'Append-only. No UPDATE or DELETE policy exists, by design — history is immutable.';

create index if not exists paper_versions_section_idx
  on public.paper_versions (section_id, version_number desc);
create index if not exists paper_versions_paper_idx
  on public.paper_versions (paper_id, created_at desc);

-- Versioning runs as two triggers on purpose:
--   BEFORE  — bumps current_version on the row being written
--   AFTER   — writes the history row (the section PK must exist first, or the
--             paper_versions FK fails on INSERT)
create or replace function public.bump_section_version()
returns trigger
language plpgsql
as $$
begin
  if new.content is null or new.content = '' then
    return new;                       -- never version an empty placeholder
  end if;

  if tg_op = 'INSERT' then
    new.current_version := 1;
    return new;
  end if;

  -- UPDATE: only version a genuine textual change
  if new.content is not distinct from old.content
     and new.latex_content is not distinct from old.latex_content then
    return new;
  end if;

  new.current_version := coalesce(old.current_version, 0) + 1;
  return new;
end;
$$;

create trigger paper_sections_bump_version
  before insert or update of content, latex_content on public.paper_sections
  for each row execute function public.bump_section_version();

create or replace function public.snapshot_section_version()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  v_source public.version_source;
begin
  if new.current_version = 0 or new.content is null or new.content = '' then
    return null;
  end if;

  -- BEFORE trigger left the counter alone => nothing to snapshot
  if tg_op = 'UPDATE' and new.current_version = old.current_version then
    return null;
  end if;

  v_source := case
                when tg_op = 'INSERT'         then 'generation'::public.version_source
                when new.status = 'edited'    then 'manual_edit'::public.version_source
                when new.status = 'generated' then 'regeneration'::public.version_source
                else 'manual_edit'::public.version_source
              end;

  insert into public.paper_versions
    (paper_id, section_id, version_number, content, source, created_by)
  values
    (new.paper_id, new.id, new.current_version, new.content, v_source, auth.uid())
  on conflict (paper_id, section_id, version_number) do nothing;

  return null;
end;
$$;

create trigger paper_sections_snapshot
  after insert or update of content, latex_content on public.paper_sections
  for each row execute function public.snapshot_section_version();

-- Keep papers.abstract and papers.updated_at in step with the abstract section.
create or replace function public.sync_paper_abstract()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  if new.section_key = 'abstract' then
    update public.papers
       set abstract = new.content, updated_at = now()
     where id = new.paper_id;
  else
    update public.papers set updated_at = now() where id = new.paper_id;
  end if;
  return null;
end;
$$;

create trigger paper_sections_sync_paper
  after insert or update of content on public.paper_sections
  for each row execute function public.sync_paper_abstract();

-- ---------------------------------------------------------------------------
-- RLS
-- ---------------------------------------------------------------------------
alter table public.papers          enable row level security;
alter table public.paper_authors   enable row level security;
alter table public.paper_sections  enable row level security;
alter table public.paper_versions  enable row level security;

-- papers: direct ownership
drop policy if exists "owner selects papers" on public.papers;
create policy "owner selects papers" on public.papers for select
  to authenticated using (auth.uid() = user_id);

drop policy if exists "owner inserts papers" on public.papers;
create policy "owner inserts papers" on public.papers for insert
  to authenticated with check (auth.uid() = user_id);

drop policy if exists "owner updates papers" on public.papers;
create policy "owner updates papers" on public.papers for update
  to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "owner deletes papers" on public.papers;
create policy "owner deletes papers" on public.papers for delete
  to authenticated using (auth.uid() = user_id);

-- Helper so child-table policies stay readable and use the papers PK index.
create or replace function public.owns_paper(p_paper_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.papers p
     where p.id = p_paper_id and p.user_id = auth.uid()
  );
$$;

-- paper_authors
drop policy if exists "owner rw authors" on public.paper_authors;
create policy "owner rw authors" on public.paper_authors for all
  to authenticated
  using (public.owns_paper(paper_id))
  with check (public.owns_paper(paper_id));

-- paper_sections
drop policy if exists "owner rw sections" on public.paper_sections;
create policy "owner rw sections" on public.paper_sections for all
  to authenticated
  using (public.owns_paper(paper_id))
  with check (public.owns_paper(paper_id));

-- paper_versions: readable and insertable by the owner, never mutable.
drop policy if exists "owner selects versions" on public.paper_versions;
create policy "owner selects versions" on public.paper_versions for select
  to authenticated using (public.owns_paper(paper_id));

drop policy if exists "owner inserts versions" on public.paper_versions;
create policy "owner inserts versions" on public.paper_versions for insert
  to authenticated with check (public.owns_paper(paper_id));
-- Deliberately no UPDATE / DELETE policy.
