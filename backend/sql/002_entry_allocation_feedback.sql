-- 002_entry_allocation_feedback.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 001_eventbrite_intake.sql.
--
-- 1. Users enter from the Communication Centre with a one-time pass:
--    accounts_user gets the Communication Centre user id, and used passes
--    are recorded so each one works only once. Roles become director / agent.
-- 2. Directors allocate events to agents (or to all agents).
-- 3. Optional feedback calls after an event: a 1-5 rating and a comment.

BEGIN;

-- 1. Entry from the Communication Centre --------------------------------------

ALTER TABLE public.accounts_user ADD COLUMN cc_user_id integer;
ALTER TABLE public.accounts_user ADD CONSTRAINT accounts_user_cc_user_id_key UNIQUE (cc_user_id);

CREATE TABLE public.accounts_entrypassuse (
  jti      varchar(64) PRIMARY KEY,
  used_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX accounts_entrypassuse_used_at_idx ON public.accounts_entrypassuse (used_at);

-- 2. Event allocation ---------------------------------------------------------

ALTER TABLE public.api_events_event ADD COLUMN allocate_all_agents boolean NOT NULL DEFAULT false;

CREATE TABLE public.api_events_eventallocation (
  id             uuid PRIMARY KEY,
  event_id       uuid NOT NULL REFERENCES public.api_events_event (id) DEFERRABLE INITIALLY DEFERRED,
  agent_id       uuid NOT NULL REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  created_by_id  uuid REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT event_allocation_event_agent_unique UNIQUE (event_id, agent_id)
);
CREATE INDEX api_events_eventallocation_agent_id_idx ON public.api_events_eventallocation (agent_id);
CREATE INDEX api_events_eventallocation_created_by_id_idx ON public.api_events_eventallocation (created_by_id);

-- 3. Feedback calls -----------------------------------------------------------

CREATE TABLE public.api_events_feedbackcall (
  id            uuid PRIMARY KEY,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  booking_id    uuid NOT NULL UNIQUE REFERENCES public.api_events_registration (id) DEFERRABLE INITIALLY DEFERRED,
  outcome       varchar(20) NOT NULL,
  rating        smallint,
  comment       text NOT NULL DEFAULT '',
  called_by_id  uuid REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  called_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT feedback_outcome_valid CHECK (outcome IN ('answered', 'no_answer', 'declined')),
  CONSTRAINT feedback_rating_range CHECK (rating IS NULL OR rating BETWEEN 1 AND 5),
  CONSTRAINT feedback_answered_has_rating CHECK (outcome <> 'answered' OR rating IS NOT NULL)
);
CREATE INDEX api_events_feedbackcall_called_by_id_idx ON public.api_events_feedbackcall (called_by_id);
CREATE INDEX api_events_feedbackcall_called_at_idx ON public.api_events_feedbackcall (called_at);

COMMIT;
