-- Extend the slim `chat_session_details` view so user turn `images` metadata
-- is projected alongside `status`, `map_artifacts`, and `model.tool_calls`
-- without pulling multi-megabyte inline Base64 data URLs across PostgREST
-- (Base64 bytes are served on demand by `/api/chat/sessions/{id}/images/{image_id}`).
-- Runtime reads/writes still target the `chat_sessions` table directly.

drop view if exists chat_session_details;

create view chat_session_details as
select
  s.session_id,
  s.client_id,
  s.intent,
  s.active_subagent,
  s.status,
  s.last_error,
  s.turn_index,
  s.previous_response_id,
  s.working_memory - 'worker_runs' as working_memory,
  coalesce(
    (
      select jsonb_agg(
        jsonb_build_object(
          'role', e.t -> 'role',
          'agent', e.t -> 'agent',
          'name', e.t -> 'name',
          'call_id', e.t -> 'call_id',
          'worker_run_id', e.t -> 'worker_run_id',
          'scope', e.t -> 'scope',
          'created_at', e.t -> 'created_at',
          'content', case
            when e.t ->> 'role' = 'user'
              or (e.t ->> 'role' = 'assistant' and coalesce(e.t ->> 'scope', 'conversation') = 'conversation')
            then e.t -> 'content'
            else '""'::jsonb
          end,
          'payload', jsonb_strip_nulls(jsonb_build_object(
            'status', e.t -> 'payload' -> 'status',
            'images', case
              when e.t ->> 'role' = 'user'
                and jsonb_typeof(e.t -> 'payload' -> 'images') = 'array'
              then (
                select coalesce(
                  jsonb_agg(
                    jsonb_strip_nulls(jsonb_build_object(
                      'id', item.val -> 'id',
                      'name', item.val -> 'name',
                      'mime_type', item.val -> 'mime_type',
                      'size_bytes', item.val -> 'size_bytes',
                      'width', item.val -> 'width',
                      'height', item.val -> 'height',
                      'url', case
                        when coalesce(item.val ->> 'url', '') ilike 'data:%'
                          and coalesce(item.val ->> 'id', '') <> ''
                        then null
                        else item.val -> 'url'
                      end
                    ))
                    order by item.idx
                  ),
                  '[]'::jsonb
                )
                from jsonb_array_elements(e.t -> 'payload' -> 'images') with ordinality as item(val, idx)
              )
              else null
            end,
            'map_artifacts', e.t -> 'payload' -> 'map_artifacts',
            'model', case
              when jsonb_typeof(e.t -> 'payload' -> 'model') = 'object' then jsonb_build_object(
                'tool_calls',
                coalesce(e.t -> 'payload' -> 'model' -> 'tool_calls', 'null'::jsonb)
                  not in ('null'::jsonb, '[]'::jsonb, '{}'::jsonb, '""'::jsonb, 'false'::jsonb, '0'::jsonb)
              )
            end
          ))
        )
        order by e.i
      )
      from jsonb_array_elements(s.turns) with ordinality as e(t, i)
    ),
    '[]'::jsonb
  ) as turns,
  s.created_at,
  s.updated_at
from chat_sessions s;

revoke all on chat_session_details from anon, authenticated;
