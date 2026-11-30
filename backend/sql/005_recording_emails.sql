-- 005_recording_emails.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 004_zoom_attendance.sql.
--
-- "Email the recording" (api_events/recording_email.py):
--   * api_events_zoomattendancecheck.recording_url / recording_passcode: the
--     meeting's Zoom cloud recording, when the Communication Centre finds one.
--   * api_events_recordingemail: one press of Send (wording, link, who sent it).
--   * api_events_recordingemailrecipient: one row per booked person; the
--     Communication Centre sends it from its mailbox and reports back. An
--     address gets an event's recording once (a failed or record-only copy
--     may be sent again).

BEGIN;

ALTER TABLE public.api_events_zoomattendancecheck ADD COLUMN recording_url varchar(2048) NOT NULL DEFAULT '';
ALTER TABLE public.api_events_zoomattendancecheck ADD COLUMN recording_passcode varchar(64) NOT NULL DEFAULT '';

CREATE TABLE public.api_events_recordingemail (
  id             uuid PRIMARY KEY,
  event_id       uuid NOT NULL REFERENCES public.api_events_event (id) DEFERRABLE INITIALLY DEFERRED,
  subject        varchar(180) NOT NULL,
  message        text NOT NULL,
  recording_url  varchar(2048) NOT NULL,
  passcode       varchar(64) NOT NULL DEFAULT '',
  created_by_id  uuid NOT NULL REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX api_events_recordingemail_event_id_idx ON public.api_events_recordingemail (event_id);
CREATE INDEX api_events_recordingemail_created_by_id_idx ON public.api_events_recordingemail (created_by_id);

CREATE TABLE public.api_events_recordingemailrecipient (
  id          uuid PRIMARY KEY,
  batch_id    uuid NOT NULL REFERENCES public.api_events_recordingemail (id) DEFERRABLE INITIALLY DEFERRED,
  event_id    uuid NOT NULL REFERENCES public.api_events_event (id) DEFERRABLE INITIALLY DEFERRED,
  booking_id  uuid NOT NULL REFERENCES public.api_events_registration (id) DEFERRABLE INITIALLY DEFERRED,
  address     varchar(254) NOT NULL,
  name        varchar(255) NOT NULL DEFAULT '',
  status      varchar(10) NOT NULL DEFAULT 'queued',
  detail      varchar(500) NOT NULL DEFAULT '',
  sent_at     timestamptz,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT recording_email_status_valid CHECK (status IN ('queued', 'sent', 'dry_run', 'failed'))
);
CREATE INDEX api_events_recordingemailrecipient_batch_id_idx ON public.api_events_recordingemailrecipient (batch_id);
CREATE INDEX api_events_recordingemailrecipient_event_id_idx ON public.api_events_recordingemailrecipient (event_id);
CREATE INDEX api_events_recordingemailrecipient_booking_id_idx ON public.api_events_recordingemailrecipient (booking_id);
CREATE INDEX recording_email_status_idx ON public.api_events_recordingemailrecipient (status);
CREATE UNIQUE INDEX recording_email_once ON public.api_events_recordingemailrecipient (event_id, address) WHERE status IN ('queued', 'sent');

COMMIT;
