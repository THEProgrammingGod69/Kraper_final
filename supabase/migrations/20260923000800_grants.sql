-- ============================================================================
-- Kraper :: 0008 — Explicit grants
-- ============================================================================
-- Supabase's default privileges usually cover this, but being explicit means the
-- schema behaves the same on a local `supabase start`, a fresh cloud project, and
-- a self-hosted instance. RLS still decides which ROWS are visible; these grants
-- only decide which TABLES are reachable.
-- ============================================================================

grant usage on schema public to anon, authenticated, service_role;

-- Authenticated users: full DML, gated by the RLS policies in earlier migrations.
grant select, insert, update, delete on all tables in schema public to authenticated;
grant usage, select on all sequences in schema public to authenticated;
grant execute on all functions in schema public to authenticated;

-- Anonymous visitors: read-only, and only where a policy allows it
-- (in practice: plan_limits, for the pricing page).
grant select on all tables in schema public to anon;
grant execute on function public.monthly_usage(public.generation_kind) to authenticated;
grant execute on function public.can_generate(public.generation_kind) to authenticated;
grant execute on function public.owns_paper(uuid) to authenticated;

-- Backend service (Flask RAG service, scraper) bypasses RLS via the service key.
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;

-- Anything added by a future migration inherits the same shape.
alter default privileges in schema public
  grant select, insert, update, delete on tables to authenticated;
alter default privileges in schema public
  grant select on tables to anon;
alter default privileges in schema public
  grant all on tables to service_role;
alter default privileges in schema public
  grant usage, select on sequences to authenticated, service_role;
alter default privileges in schema public
  grant execute on functions to authenticated, service_role;

-- Revoke the ability to write reference data from the client.
revoke insert, update, delete on public.plan_limits from anon, authenticated;
revoke insert, update, delete on public.conferences  from anon, authenticated;
