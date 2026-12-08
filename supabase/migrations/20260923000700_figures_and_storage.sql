-- ============================================================================
-- Kraper :: 0007 — Figures/assets table + Storage bucket policies
-- ============================================================================
-- The System Architecture prompt emits [IMAGE SUGGESTION: ...] placeholders.
-- This is where the user's uploaded diagrams land so exports can resolve them.
-- ============================================================================

create table if not exists public.paper_assets (
  id           uuid primary key default gen_random_uuid(),
  paper_id     uuid not null references public.papers(id) on delete cascade,
  section_id   uuid references public.paper_sections(id) on delete set null,

  storage_path text not null unique,           -- 'paper-assets/<user_id>/<paper_id>/<file>'
  file_name    text not null,
  mime_type    text,
  size_bytes   bigint,

  label        text,                           -- 'Fig. 1'
  caption      text,
  display_order smallint not null default 0,

  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),

  constraint paper_assets_size_sane check (size_bytes is null or size_bytes <= 26214400) -- 25 MB
);

create index if not exists paper_assets_paper_idx on public.paper_assets (paper_id, display_order);

create trigger paper_assets_set_updated_at
  before update on public.paper_assets
  for each row execute function public.set_updated_at();

alter table public.paper_assets enable row level security;

drop policy if exists "owner rw assets" on public.paper_assets;
create policy "owner rw assets" on public.paper_assets for all
  to authenticated
  using (public.owns_paper(paper_id))
  with check (public.owns_paper(paper_id));

-- ---------------------------------------------------------------------------
-- Storage bucket — private, one folder per user
-- ---------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'paper-assets',
  'paper-assets',
  false,
  26214400,
  array['image/png', 'image/jpeg', 'image/svg+xml', 'image/webp', 'application/pdf']
)
on conflict (id) do nothing;

-- Path convention: <user_id>/<paper_id>/<filename>
-- storage.foldername(name)[1] is therefore the owner's uuid.
drop policy if exists "users read own paper assets" on storage.objects;
create policy "users read own paper assets"
  on storage.objects for select
  to authenticated
  using (
    bucket_id = 'paper-assets'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "users upload own paper assets" on storage.objects;
create policy "users upload own paper assets"
  on storage.objects for insert
  to authenticated
  with check (
    bucket_id = 'paper-assets'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "users update own paper assets" on storage.objects;
create policy "users update own paper assets"
  on storage.objects for update
  to authenticated
  using (
    bucket_id = 'paper-assets'
    and (storage.foldername(name))[1] = auth.uid()::text
  );

drop policy if exists "users delete own paper assets" on storage.objects;
create policy "users delete own paper assets"
  on storage.objects for delete
  to authenticated
  using (
    bucket_id = 'paper-assets'
    and (storage.foldername(name))[1] = auth.uid()::text
  );
