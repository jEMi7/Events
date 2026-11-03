-- 003_event_calls.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 002_entry_allocation_feedback.sql.
--
-- Calls through Zoom Phone, the same way the Communication Centre calls:
--   * accounts_user.zoom_phone_number: the agent's Zoom line (sent by the
--     Communication Centre), used as the caller ID when dialling.
--   * api_events_eventcall: one row per press of Call. The Communication Centre
--     matches it to the Zoom call and fills in the result, length, recordings
--     and transcript.

BEGIN;

ALTER TABLE public.accounts_user ADD COLUMN zoom_phone_number varchar(20) NOT NULL DEFAULT '';

CREATE TABLE public.api_events_eventcall (
  id                 uuid PRIMARY KEY,
  booking_id         uuid NOT NULL REFERENCES public.api_events_registration (id) DEFERRABLE INITIALLY DEFERRED,
  agent_id           uuid NOT NULL REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  number             varchar(20) NOT NULL,
  dialled_at         timestamptz NOT NULL DEFAULT now(),
  status             varchar(12) NOT NULL DEFAULT 'pending',
  cc_call_id         integer,
  result             varchar(32) NOT NULL DEFAULT '',
  started_at         timestamptz,
  duration_seconds   integer CHECK (duration_seconds IS NULL OR duration_seconds >= 0),
  recordings         jsonb NOT NULL DEFAULT '[]'::jsonb,
  transcript_status  varchar(16) NOT NULL DEFAULT '',
  transcript_text    text NOT NULL DEFAULT '',
  updated_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT event_call_status_valid CHECK (status IN ('pending', 'matched', 'unmatched'))
);
CREATE INDEX api_events_eventcall_booking_id_idx ON public.api_events_eventcall (booking_id);
CREATE INDEX api_events_eventcall_agent_id_idx ON public.api_events_eventcall (agent_id);
CREATE INDEX api_events_eventcall_dialled_at_idx ON public.api_events_eventcall (dialled_at);
CREATE INDEX event_call_status_idx ON public.api_events_eventcall (status, dialled_at);
CREATE UNIQUE INDEX event_call_cc_call_unique ON public.api_events_eventcall (cc_call_id) WHERE cc_call_id IS NOT NULL;

COMMIT;
