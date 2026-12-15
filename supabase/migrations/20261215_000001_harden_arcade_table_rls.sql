-- Security hardening (P1-2): lock down direct table access on arcade & ETL tables.
--
-- Public/read-only arcade queries continue to go through the parameterized
-- `security definer` RPCs (`arcadegent_search_shops`, `arcadegent_get_shop`,
-- `arcadegent_list_regions`, `arcadegent_data_health`), while backend/ETL
-- writes use `service_role` or direct database credentials.
--
-- Enabling RLS without permissive policies AND revoking direct privileges
-- ensures that holding the Supabase anon key cannot read, modify or delete
-- `arcade_shops`, `arcade_titles`, or `ingest_runs` via PostgREST.

alter table if exists public.arcade_shops enable row level security;
alter table if exists public.arcade_titles enable row level security;
alter table if exists public.ingest_runs enable row level security;
alter table if exists public.chat_sessions enable row level security;
alter table if exists public.chat_session_pins enable row level security;

revoke all on table public.arcade_shops from anon, authenticated;
revoke all on table public.arcade_titles from anon, authenticated;
revoke all on table public.ingest_runs from anon, authenticated;
revoke all on table public.chat_sessions from anon, authenticated;
revoke all on table public.chat_session_pins from anon, authenticated;

-- Also prevent direct PostgREST invocation of the legacy unscoped helper.
revoke all on function public.search_nearby_arcades(double precision, double precision, int, int) from public, anon, authenticated;
