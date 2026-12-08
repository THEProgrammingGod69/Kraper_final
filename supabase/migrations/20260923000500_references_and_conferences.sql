-- ============================================================================
-- Kraper :: 0005 — Citations, conference catalogue, bookmarks & submissions
-- ============================================================================

-- ---------------------------------------------------------------------------
-- paper_references
-- ---------------------------------------------------------------------------
-- This table exists to fix a real problem in the current generator: the
-- References prompt tells the model to invent "realistic-looking" citations.
-- Storing each reference with its provenance and a verification flag means the
-- UI can mark unverified citations instead of shipping fabricated ones.
-- ---------------------------------------------------------------------------
create table if not exists public.paper_references (
  id             uuid primary key default gen_random_uuid(),
  paper_id       uuid not null references public.papers(id) on delete cascade,
  position       smallint not null,            -- the [1], [2] bracket number

  raw_citation   text not null,                -- fully formatted IEEE string
  title          text,
  authors        text,
  venue          text,
  year           smallint,
  doi            text,
  url            text,

  source         public.reference_source not null default 'llm_generated',
  is_verified    boolean not null default false,
  verified_at    timestamptz,
  verification_note text,

  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),

  unique (paper_id, position),
  constraint paper_references_year_sane check (year is null or (year between 1900 and 2100)),
  -- Anything resolved against a real index must carry an identifier.
  constraint paper_references_verified_needs_id
    check (not is_verified or doi is not null or url is not null)
);

comment on column public.paper_references.source is
  'llm_generated means the model invented it. Surface those as unverified in the UI.';

create index if not exists paper_references_paper_idx on public.paper_references (paper_id, position);
create index if not exists paper_references_doi_idx   on public.paper_references (doi) where doi is not null;

create trigger paper_references_set_updated_at
  before update on public.paper_references
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- conferences — shared catalogue cached from the scraper. Public read.
-- ---------------------------------------------------------------------------
create table if not exists public.conferences (
  id              uuid primary key default gen_random_uuid(),
  external_id     text unique,                 -- e.g. 'conf_cvpr_2026' from the scraper
  acronym         text,
  name            text not null,
  domain          text,
  description     text,

  location        text,
  starts_on       date,
  ends_on         date,
  dates_text      text,                        -- scraper often returns free text
  submission_deadline date,
  deadline_text   text,

  website         text,
  impact_factor   numeric(5,3),
  h_index         integer,
  ranking         text,                        -- CORE A*, A, B…
  is_indexed_scopus boolean,

  source          text not null default 'unknown',  -- wikicfp | openalex | llm | fallback
  raw             jsonb not null default '{}'::jsonb,
  fetched_at      timestamptz not null default now(),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),

  constraint conferences_dates_ordered check (ends_on is null or starts_on is null or ends_on >= starts_on)
);

comment on table public.conferences is
  'Shared cache written by the scraper (service role). Every signed-in user reads the same rows.';

create index if not exists conferences_domain_idx   on public.conferences (domain);
create index if not exists conferences_deadline_idx on public.conferences (submission_deadline)
  where submission_deadline is not null;
create index if not exists conferences_name_trgm_idx on public.conferences using gin (name gin_trgm_ops);

create trigger conferences_set_updated_at
  before update on public.conferences
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- saved_conferences — a user's bookmarks, optionally tied to a paper
-- ---------------------------------------------------------------------------
create table if not exists public.saved_conferences (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid not null references public.profiles(id) on delete cascade,
  conference_id     uuid not null references public.conferences(id) on delete cascade,
  paper_id          uuid references public.papers(id) on delete set null,

  status            public.submission_status not null default 'bookmarked',
  target_deadline   date,                      -- user override of the scraped deadline
  notes             text,
  submitted_at      timestamptz,
  decision_at       timestamptz,

  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),

  -- One row per (user, conference, paper). NULLS NOT DISTINCT so a user cannot
  -- bookmark the same venue twice with no paper attached.
  unique nulls not distinct (user_id, conference_id, paper_id)
);

create index if not exists saved_conferences_user_idx     on public.saved_conferences (user_id, created_at desc);
create index if not exists saved_conferences_paper_idx    on public.saved_conferences (paper_id) where paper_id is not null;
create index if not exists saved_conferences_deadline_idx on public.saved_conferences (user_id, target_deadline)
  where target_deadline is not null;

create trigger saved_conferences_set_updated_at
  before update on public.saved_conferences
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- RLS
-- ---------------------------------------------------------------------------
alter table public.paper_references   enable row level security;
alter table public.conferences        enable row level security;
alter table public.saved_conferences  enable row level security;

drop policy if exists "owner rw references" on public.paper_references;
create policy "owner rw references" on public.paper_references for all
  to authenticated
  using (public.owns_paper(paper_id))
  with check (public.owns_paper(paper_id));

-- Conferences: everyone signed in can read; only the service role writes.
drop policy if exists "conferences readable by users" on public.conferences;
create policy "conferences readable by users" on public.conferences for select
  to authenticated using (true);

drop policy if exists "owner rw saved conferences" on public.saved_conferences;
create policy "owner rw saved conferences" on public.saved_conferences for all
  to authenticated
  using (auth.uid() = user_id)
  with check (
    auth.uid() = user_id
    and (paper_id is null or public.owns_paper(paper_id))
  );
