-- 006_email_templates.sql
-- Events database (Neon project "Events", branch "Events", database neondb).
-- Run once in the Neon SQL editor, after 005_recording_emails.sql.
--
-- Follow-up email templates (api_events/email_templates.py):
--   * api_events_emailtemplate: the templates directors write on the Email templates page, each for the people who
--     attended an event or for those who missed it.
--   * api_events_recordingemailrecipient gains the group each person was emailed as, the template, and the email
--     exactly as it was sent (subject, plain text, HTML).
--   * The two PMP with AI templates. Their links marked ADD-LINK need the real web addresses (on the Email
--     templates page) before they can be sent; until then they show "Needs fixing" and can only be previewed.

BEGIN;

CREATE TABLE public.api_events_emailtemplate (
  id             uuid PRIMARY KEY,
  name           varchar(120) NOT NULL UNIQUE,
  audience       varchar(10) NOT NULL,
  match_words    varchar(500) NOT NULL DEFAULT '',
  subject        varchar(180) NOT NULL,
  body           text NOT NULL,
  archived       boolean NOT NULL DEFAULT false,
  created_by_id  uuid REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  updated_by_id  uuid REFERENCES public.accounts_user (id) DEFERRABLE INITIALLY DEFERRED,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT email_template_audience_valid CHECK (audience IN ('attended', 'absent'))
);
CREATE INDEX api_events_emailtemplate_created_by_id_idx ON public.api_events_emailtemplate (created_by_id);
CREATE INDEX api_events_emailtemplate_updated_by_id_idx ON public.api_events_emailtemplate (updated_by_id);

ALTER TABLE public.api_events_recordingemailrecipient
  ADD COLUMN audience      varchar(10) NOT NULL DEFAULT '',
  ADD COLUMN template_id   uuid REFERENCES public.api_events_emailtemplate (id) DEFERRABLE INITIALLY DEFERRED,
  ADD COLUMN subject       varchar(180) NOT NULL DEFAULT '',
  ADD COLUMN message_text  text NOT NULL DEFAULT '',
  ADD COLUMN message_html  text NOT NULL DEFAULT '';
CREATE INDEX api_events_recordingemailrecipient_template_id_idx ON public.api_events_recordingemailrecipient (template_id);

INSERT INTO public.api_events_emailtemplate (id, name, audience, match_words, subject, body) VALUES
(gen_random_uuid(), 'PMP with AI – Attended', 'attended', 'PMP, Project Management Professional',
 'Thank you for attending {event_name}',
$tpl$Thank you for attending {event_name}. It was lovely to have you with us, and I hope you found the session informative and useful. If you would like to revisit anything shared during the session, you can watch the recording using the button below and explore all the key details about the programme.

{recording_button}

You can also book an information session if you would like to discuss the programme in more detail. This is a one-to-one meeting with our director or one of our coaches, where we can answer your questions and guide you through the next steps. You can book it here: [Book an information session](ADD-LINK).

You can also find this programme on our website: [Kent Business College](ADD-LINK).

To secure your place, please follow the steps below, in order, with your employer. This ensures a smooth enrolment and guarantees your place in the cohort before it begins.

# Enrolment steps

1. **Sign the digital contract:** your employer should review the whole contract carefully and sign it here: [Sign the Agreement](ADD-LINK).
2. **Add us to the Apprenticeship Digital Account Service (DAS):** log in to the [Government Apprenticeship DAS](https://accounts.manage-apprenticeships.service.gov.uk/) account. If your employer does not have an account yet, they only need their Government Gateway username and password to create one. Once it is created, add us as your training provider using our UKPRN: **10093689**. [Watch how to do it](ADD-LINK).
3. **Book an enrolment appointment (30 minutes):** please have your passport, GCSE certificates (if available), any other qualifications and your National Insurance number ready. [Book an enrolment appointment](ADD-LINK).

# What the funding includes

This programme offers a comprehensive funding package designed to support learners throughout their apprenticeship.

- Tutoring and learning materials are covered by Department for Education apprenticeship funding.
- Kent Business College also covers selected additional costs for up to 40 learners per cohort: membership fees, registration fees, exam costs, transport to optional workshops, and the graduation ceremony and rewards.
- A laptop prize goes to the learner with the highest attendance and performance scores.

There are no hidden costs, extra fees or unexpected expenses. The Kent Business College additional support fund is limited to 40 learners per cohort and is allocated on a first-come, first-served basis.

If you have any questions or need any further help, please get in touch. We are here to support you every step of the way and look forward to welcoming you onto the programme.$tpl$),
(gen_random_uuid(), 'PMP with AI – Absent', 'absent', 'PMP, Project Management Professional',
 'Sorry we missed you: {event_name}',
$tpl$We were sorry to miss you at {event_name}. We completely understand that work commitments or other circumstances can get in the way. You can watch the recording using the button below and explore all the key details about the programme.

{recording_button}

You can book an information session if you would like to discuss the programme in more detail. This is a one-to-one meeting with our director or one of our coaches, where we can answer your questions and guide you through the next steps. You can book it here: [Book an information session](ADD-LINK).

You can also find this programme on our website: [Kent Business College](ADD-LINK).

To secure your place, please follow the steps below, in order, with your employer. This ensures a smooth enrolment and guarantees your place in the cohort before it begins.

# Enrolment steps

1. **Sign the digital contract:** your employer should review the whole contract carefully and sign it here: [Sign the Agreement](ADD-LINK).
2. **Add us to the Apprenticeship Digital Account Service (DAS):** log in to the [Government Apprenticeship DAS](https://accounts.manage-apprenticeships.service.gov.uk/) account. If your employer does not have an account yet, they only need their Government Gateway username and password to create one. Once it is created, add us as your training provider using our UKPRN: **10093689**. [Watch how to do it](ADD-LINK).
3. **Book an enrolment appointment (30 minutes):** please have your passport, GCSE certificates (if available), any other qualifications and your National Insurance number ready. [Book an enrolment appointment](ADD-LINK).

# What the funding includes

This programme offers a comprehensive funding package designed to support learners throughout their apprenticeship.

- Tutoring and learning materials are covered by Department for Education apprenticeship funding.
- Kent Business College also covers selected additional costs for up to 40 learners per cohort: membership fees, registration fees, exam costs, transport to optional workshops, and the graduation ceremony and rewards.
- A laptop prize goes to the learner with the highest attendance and performance scores.

There are no hidden costs, extra fees or unexpected expenses. The Kent Business College additional support fund is limited to 40 learners per cohort and is allocated on a first-come, first-served basis.

If you have any questions or need any further help, please get in touch. We are here to support you every step of the way and look forward to welcoming you onto the programme.$tpl$);

COMMIT;
