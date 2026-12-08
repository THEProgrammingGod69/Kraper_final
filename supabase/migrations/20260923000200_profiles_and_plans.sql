-- ============================================================================
-- Kraper :: 0002 — Profiles (1:1 with auth.users) and plan limits
-- ============================================================================

-- ---------------------------------------------------------------------------
-- plan_limits — reference table, publicly readable, writable only by service role
-- ---------------------------------------------------------------------------
create table if not exists public.plan_limits (
  tier                          public.subscription_tier primary key,
  label                         text    not null,
  monthly_paper_generations     integer not null,   -- -1 = unlimited
  monthly_section_regenerations integer not null,
  monthly_conference_searches   integer not null,
  max_saved_papers              integer not null,
  max_authors_per_paper         integer not null,
  allows_docx_export            boolean not null default true,
  allows_pdf_export             boolean not null default true,
  allows_latex_export           boolean not null default true,
  created_at                    timestamptz not null default now()
);

comment on table public.plan_limits is
  'Quota reference data. -1 means unlimited. Seeded in supabase/seed.sql.';

alter table public.plan_limits enable row level security;

drop policy if exists "plan limits are public" on public.plan_limits;
create policy "plan limits are public"
  on public.plan_limits for select
  to anon, authenticated
  using (true);
-- No insert/update/delete policies: only the service role can change limits.

-- ---------------------------------------------------------------------------
-- profiles
-- ---------------------------------------------------------------------------
create table if not exists public.profiles (
  id                      uuid primary key references auth.users(id) on delete cascade,
  email                   text not null,
  full_name               text,
  avatar_url              text,
  institution             text,
  department              text,
  orcid                   text,
  research_interests      text[] not null default '{}',
  subscription_tier       public.subscription_tier not null default 'free',
  subscription_expires_at timestamptz,
  onboarded_at            timestamptz,
  created_at              timestamptz not null default now(),
  updated_at              timestamptz not null default now(),

  constraint profiles_orcid_format
    check (orcid is null or orcid ~ '^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$')
);

comment on table public.profiles is
  'Public-facing user data. auth.users stays private; this is what the app reads.';
comment on column public.profiles.subscription_tier is
  'Never let the client write this — see the UPDATE policy below.';

create index if not exists profiles_tier_idx on public.profiles (subscription_tier);

create trigger profiles_set_updated_at
  before update on public.profiles
  for each row execute function public.set_updated_at();

alter table public.profiles enable row level security;

drop policy if exists "users read own profile" on public.profiles;
create policy "users read own profile"
  on public.profiles for select
  to authenticated
  using (auth.uid() = id);

drop policy if exists "users update own profile" on public.profiles;
create policy "users update own profile"
  on public.profiles for update
  to authenticated
  using (auth.uid() = id)
  with check (auth.uid() = id);

-- NOTE: no INSERT policy on purpose. Rows are created by the signup trigger
-- below (security definer), never by the client.
-- NOTE: no DELETE policy. Deleting auth.users cascades to this table.

-- ---------------------------------------------------------------------------
-- Guard: a user must not be able to promote themselves to 'pro'
-- ---------------------------------------------------------------------------
create or replace function public.protect_subscription_fields()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  -- Service role (no JWT claim) may change anything; authenticated users may not.
  if auth.uid() is not null then
    new.subscription_tier       := old.subscription_tier;
    new.subscription_expires_at := old.subscription_expires_at;
  end if;
  return new;
end;
$$;

create trigger profiles_protect_subscription
  before update on public.profiles
  for each row execute function public.protect_subscription_fields();

-- ---------------------------------------------------------------------------
-- Signup trigger: create a profile row for every new auth user
-- ---------------------------------------------------------------------------
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (id, email, full_name, avatar_url)
  values (
    new.id,
    coalesce(new.email, ''),
    -- Google returns full_name/name; email signup returns neither.
    coalesce(
      new.raw_user_meta_data ->> 'full_name',
      new.raw_user_meta_data ->> 'name',
      split_part(coalesce(new.email, ''), '@', 1)
    ),
    coalesce(
      new.raw_user_meta_data ->> 'avatar_url',
      new.raw_user_meta_data ->> 'picture'
    )
  )
  on conflict (id) do nothing;

  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- Keep email in sync if the user changes it in auth.
create or replace function public.handle_user_email_change()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  if new.email is distinct from old.email then
    update public.profiles set email = coalesce(new.email, '') where id = new.id;
  end if;
  return new;
end;
$$;

drop trigger if exists on_auth_user_email_changed on auth.users;
create trigger on_auth_user_email_changed
  after update of email on auth.users
  for each row execute function public.handle_user_email_change();
