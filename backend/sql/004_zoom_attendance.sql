-- 004_zoom_attendance.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 003_event_calls.sql.
--
-- Attendance from Zoom's participant report (api_events/zoom_attendance.py):
--   * api_events_operationalstatus.attendance_source: who set actual_attendance
--     last ('' nobody, 'manual' a person, 'zoom' the report). The report never
--     changes a person's mark.
--   * api_events_zoomattendancecheck: the last read of each event's report.
--   * api_events_zoomparticipant: each person in the report (rejoins joined
--     into one), their time in the meeting and the booking they matched.

BEGIN;

ALTER TABLE public.api_events_operationalstatus ADD COLUMN attendance_source varchar(8) NOT NULL DEFAULT '';
ALTER TABLE public.api_events_operationalstatus ADD CONSTRAINT valid_attendance_source
  CHECK (attendance_source IN ('', 'manual', 'zoom'));
-- Marks already set were set by a person.
UPDATE public.api_events_operationalstatus SET attendance_source = 'manual' WHERE actual_attendance <> 'unknown';

CREATE TABLE public.api_events_zoomattendancecheck (
  event_id            uuid PRIMARY KEY REFERENCES public.api_events_event (id) DEFERRABLE INITIALLY DEFERRED,
  meeting_id          varchar(20) NOT NULL,
  meeting_uuid        varchar(64) NOT NULL DEFAULT '',
  meeting_started_at  timestamptz,
  status              varchar(12) NOT NULL,
  message             varchar(500) NOT NULL DEFAULT '',
  participants        integer NOT NULL DEFAULT 0 CHECK (participants >= 0),
  attempts            integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  checked_at          timestamptz NOT NULL DEFAULT now(),
  fetched_at          timestamptz,
  CONSTRAINT zoom_check_status_valid CHECK (status IN ('fetched', 'not_found', 'failed'))
);

CREATE TABLE public.api_events_zoomparticipant (
  id             uuid PRIMARY KEY,
  event_id       uuid NOT NULL REFERENCES public.api_events_event (id) DEFERRABLE INITIALLY DEFERRED,
  identity_key   varchar(512) NOT NULL,
  name           varchar(255) NOT NULL DEFAULT '',
  email          varchar(255) NOT NULL DEFAULT '',
  guest          boolean,
  first_join_at  timestamptz,
  last_leave_at  timestamptz,
  seconds        integer NOT NULL DEFAULT 0 CHECK (seconds >= 0),
  sessions       jsonb NOT NULL DEFAULT '[]'::jsonb,
  booking_id     uuid REFERENCES public.api_events_registration (id) DEFERRABLE INITIALLY DEFERRED,
  match          varchar(8) NOT NULL DEFAULT '',
  linked_by_id   uuid REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT zoom_participant_identity_unique UNIQUE (event_id, identity_key),
  CONSTRAINT zoom_participant_match_valid CHECK (match IN ('', 'email', 'name', 'manual'))
);
CREATE INDEX api_events_zoomparticipant_booking_id_idx ON public.api_events_zoomparticipant (booking_id);
CREATE INDEX api_events_zoomparticipant_linked_by_id_idx ON public.api_events_zoomparticipant (linked_by_id);

COMMIT;
