-- 007_recording_email_tests.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 006_email_templates.sql.
--
-- Test sends from "Email the recording" (api_events/recording_email.py, queue_test): a director types an address
-- and the chosen template goes to it, sent by the Communication Centre like any copy.
--   * api_events_recordingemailrecipient.is_test marks those copies. A test written for the sample person has no
--     booking, so booking_id may be empty, but only on a test.
--   * A test does not count as the address having been sent the recording: the "once per address" index now
--     leaves tests out.

BEGIN;

ALTER TABLE public.api_events_recordingemailrecipient ADD COLUMN is_test boolean NOT NULL DEFAULT false;
ALTER TABLE public.api_events_recordingemailrecipient ALTER COLUMN booking_id DROP NOT NULL;
ALTER TABLE public.api_events_recordingemailrecipient
  ADD CONSTRAINT recording_email_booked CHECK (is_test OR booking_id IS NOT NULL);

DROP INDEX public.recording_email_once;
CREATE UNIQUE INDEX recording_email_once ON public.api_events_recordingemailrecipient (event_id, address)
  WHERE status IN ('queued', 'sent') AND NOT is_test;

COMMIT;
