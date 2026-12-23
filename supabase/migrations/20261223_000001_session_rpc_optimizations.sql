-- Single-RTT RPC helpers for chat session list and pin/unpin operations.
-- Eliminates multi-roundtrip PostgREST queries while preserving
-- `chat_sessions.updated_at` immutability on pin/unpin.

create or replace function public.arcadegent_list_session_summaries(
  p_client_id text,
  p_limit integer default 50
)
returns table (
  session_id text,
  client_id text,
  intent text,
  status text,
  title text,
  preview text,
  visible_turn_count integer,
  artifact_shops jsonb,
  created_at timestamptz,
  updated_at timestamptz,
  pinned_at timestamptz
)
language sql
stable
set search_path = public
as $$
  select
    s.session_id,
    s.client_id,
    s.intent,
    s.status,
    s.title,
    s.preview,
    s.visible_turn_count,
    s.artifact_shops,
    s.created_at,
    s.updated_at,
    p.pinned_at
  from public.chat_sessions s
  left join public.chat_session_pins p
    on p.session_id = s.session_id
  where s.client_id = p_client_id
  order by s.updated_at desc
  limit greatest(1, least(coalesce(p_limit, 50), 200));
$$;

create or replace function public.arcadegent_set_session_pinned(
  p_session_id text,
  p_client_id text,
  p_pinned boolean
)
returns table (
  session_id text,
  client_id text,
  intent text,
  status text,
  title text,
  preview text,
  visible_turn_count integer,
  artifact_shops jsonb,
  created_at timestamptz,
  updated_at timestamptz,
  pinned_at timestamptz
)
language plpgsql
set search_path = public
as $$
#variable_conflict use_column
declare
  v_owner text;
  v_pinned_at timestamptz;
begin
  select s.client_id
    into v_owner
  from public.chat_sessions s
  where s.session_id = p_session_id
  limit 1;

  if not found or v_owner is distinct from p_client_id then
    return;
  end if;

  if coalesce(p_pinned, false) then
    v_pinned_at := clock_timestamp();
    insert into public.chat_session_pins (session_id, pinned_at)
    values (p_session_id, v_pinned_at)
    on conflict on constraint chat_session_pins_pkey do update
      set pinned_at = excluded.pinned_at;
  else
    delete from public.chat_session_pins p
    where p.session_id = p_session_id;
    v_pinned_at := null;
  end if;

  return query
  select
    s.session_id,
    s.client_id,
    s.intent,
    s.status,
    s.title,
    s.preview,
    s.visible_turn_count,
    s.artifact_shops,
    s.created_at,
    s.updated_at,
    v_pinned_at as pinned_at
  from public.chat_sessions s
  where s.session_id = p_session_id
  limit 1;
end;
$$;

revoke all on function public.arcadegent_list_session_summaries(text, integer) from public, anon, authenticated;
revoke all on function public.arcadegent_set_session_pinned(text, text, boolean) from public, anon, authenticated;
grant execute on function public.arcadegent_list_session_summaries(text, integer) to service_role;
grant execute on function public.arcadegent_set_session_pinned(text, text, boolean) to service_role;
