-- ============================================================================
-- Kraper :: 0006 — Generation events, quota enforcement, dashboard view
-- ============================================================================

-- ---------------------------------------------------------------------------
-- generation_events — one row per LLM call. Powers quota, cost tracking, debugging.
-- ---------------------------------------------------------------------------
create table if not exists public.generation_events (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid not null references public.profiles(id) on delete cascade,
  paper_id          uuid references public.papers(id) on delete set null,

  kind              public.generation_kind not null,
  section_key       text,                      -- set when kind = 'section'

  model             text,
  provider          text,
  prompt_tokens     integer,
  completion_tokens integer,
  total_tokens      integer,
  duration_ms       integer,

  success           boolean not null default true,
  error_message     text,

  created_at        timestamptz not null default now()
);

comment on table public.generation_events is
  'Append-only usage log. Written by the backend with the service role, or by the '
  'client via the INSERT policy below. Never updated.';

create index if not exists generation_events_user_month_idx
  on public.generation_events (user_id, kind, created_at desc);
create index if not exists generation_events_paper_idx
  on public.generation_events (paper_id) where paper_id is not null;

alter table public.generation_events enable row level security;

drop policy if exists "owner selects events" on public.generation_events;
create policy "owner selects events" on public.generation_events for select
  to authenticated using (auth.uid() = user_id);

drop policy if exists "owner inserts events" on public.generation_events;
create policy "owner inserts events" on public.generation_events for insert
  to authenticated with check (auth.uid() = user_id);
-- No UPDATE / DELETE policy: the usage log is immutable to clients.

-- ---------------------------------------------------------------------------
-- monthly_usage(kind) — successful calls this calendar month
-- ---------------------------------------------------------------------------
create or replace function public.monthly_usage(p_kind public.generation_kind)
returns integer
language sql
stable
security invoker
set search_path = public
as $$
  select count(*)::integer
    from public.generation_events
   where user_id = auth.uid()
     and kind = p_kind
     and success
     and created_at >= date_trunc('month', now());
$$;

-- ---------------------------------------------------------------------------
-- can_generate(kind) — quota check the app calls before firing a generation
-- ---------------------------------------------------------------------------
create or replace function public.can_generate(p_kind public.generation_kind)
returns boolean
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_tier  public.subscription_tier;
  v_limit integer;
  v_used  integer;
begin
  if auth.uid() is null then
    return false;
  end if;

  select subscription_tier into v_tier
    from public.profiles where id = auth.uid();

  if v_tier is null then
    return false;
  end if;

  select case p_kind
           when 'full_paper'        then monthly_paper_generations
           when 'section'           then monthly_section_regenerations
           when 'conference_search' then monthly_conference_searches
           else -1                              -- unmetered kinds
         end
    into v_limit
    from public.plan_limits
   where tier = v_tier;

  if v_limit is null or v_limit < 0 then
    return true;                                -- unlimited
  end if;

  select count(*)::integer into v_used
    from public.generation_events
   where user_id = auth.uid()
     and kind = p_kind
     and success
     and created_at >= date_trunc('month', now());

  return v_used < v_limit;
end;
$$;

comment on function public.can_generate is
  'Call from the client before starting a generation. Enforce it server-side too — '
  'this is a convenience check, not a security boundary.';

-- ---------------------------------------------------------------------------
-- Hard enforcement: reject a paper INSERT that blows the saved-papers cap
-- ---------------------------------------------------------------------------
create or replace function public.enforce_paper_cap()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  v_limit integer;
  v_count integer;
begin
  select pl.max_saved_papers into v_limit
    from public.profiles p
    join public.plan_limits pl on pl.tier = p.subscription_tier
   where p.id = new.user_id;

  if v_limit is null or v_limit < 0 then
    return new;
  end if;

  select count(*)::integer into v_count
    from public.papers where user_id = new.user_id;

  if v_count >= v_limit then
    raise exception 'Paper limit reached for your plan (% of %). Upgrade or delete a paper.',
      v_count, v_limit
      using errcode = 'check_violation';
  end if;

  return new;
end;
$$;

create trigger papers_enforce_cap
  before insert on public.papers
  for each row execute function public.enforce_paper_cap();

-- ---------------------------------------------------------------------------
-- user_dashboard — one round trip for the dashboard page
-- ---------------------------------------------------------------------------
create or replace view public.user_dashboard
with (security_invoker = true)
as
select
  p.id                       as user_id,
  p.full_name,
  p.subscription_tier,
  pl.label                   as plan_label,
  pl.monthly_paper_generations,
  (select count(*) from public.papers         pa where pa.user_id = p.id)                         as total_papers,
  (select count(*) from public.papers         pa where pa.user_id = p.id and pa.status = 'draft') as draft_papers,
  (select count(*) from public.questionnaires q  where q.user_id  = p.id and not q.is_complete)   as open_questionnaires,
  (select count(*) from public.saved_conferences s where s.user_id = p.id)                        as saved_conferences,
  (select count(*) from public.generation_events g
     where g.user_id = p.id and g.kind = 'full_paper' and g.success
       and g.created_at >= date_trunc('month', now()))                                            as papers_generated_this_month,
  (select max(pa.updated_at) from public.papers pa where pa.user_id = p.id)                       as last_activity_at
from public.profiles p
left join public.plan_limits pl on pl.tier = p.subscription_tier;

comment on view public.user_dashboard is
  'security_invoker = true, so the underlying RLS policies apply to the caller.';

grant select on public.user_dashboard to authenticated;

-- ---------------------------------------------------------------------------
-- upcoming_deadlines — saved venues with a deadline still ahead
-- ---------------------------------------------------------------------------
create or replace view public.upcoming_deadlines
with (security_invoker = true)
as
select
  sc.id          as saved_conference_id,
  sc.user_id,
  sc.paper_id,
  pa.title       as paper_title,
  c.id           as conference_id,
  c.acronym,
  c.name         as conference_name,
  coalesce(sc.target_deadline, c.submission_deadline) as deadline,
  coalesce(sc.target_deadline, c.submission_deadline) - current_date as days_remaining,
  sc.status
from public.saved_conferences sc
join public.conferences c on c.id = sc.conference_id
left join public.papers pa on pa.id = sc.paper_id
where coalesce(sc.target_deadline, c.submission_deadline) >= current_date
  and sc.status in ('bookmarked', 'preparing');

grant select on public.upcoming_deadlines to authenticated;
