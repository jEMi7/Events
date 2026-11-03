# n8n handover: Google Sheet → Events database

The "Eventbrite Events" n8n workflow currently writes to the Google Sheet
**Eventbrite Management** (tabs `Upcoming_Events_Raw` and `Upcoming_Attendees_Raw`).
It will write to two tables in the Events database instead. Everything else in the
workflow stays as it is: the Eventbrite and Zoom requests, the matching and
de-duplication, the reminder logic and the Gmail steps.

Only **six nodes** change. Nothing is deleted until the cutover at the end.

## Connection

Create one n8n **Postgres** credential:

| Field | Value |
|---|---|
| Host | given separately |
| Database | `neondb` |
| User | given separately |
| Password | given separately (never put it in the workflow, a sheet or a chat) |
| SSL | require |
| Port | 5432 |

## The two tables

### `eventbrite_events` (replaces `Upcoming_Events_Raw`)

Match column: **`master_event_key`**.

| Sheet column | Table column | Type | n8n value |
|---|---|---|---|
| Master Event Key | `master_event_key` | text, unique, required | `{{ $json.master_event_key }}` |
| Event ID | `eventbrite_event_id` | text | `{{ $json.id }}` |
| Event Name | `event_name` | text | `{{ $json.name?.text }}` |
| Description | `description` | text | `{{ $json.description?.text }}` |
| Start Date | `start_at` | timestamp with time zone | **`{{ $json.start?.utc }}`** (changed: UTC, not `start.local`) |
| End Time | `end_at` | timestamp with time zone | **`{{ $json.end?.utc }}`** (changed: UTC, not `end.local`) |
| Timezone | `timezone` | text | `{{ $json.start?.timezone }}` |
| Status | `status` | text | `{{ $json.status }}` |

`start_at` and `end_at` must be UTC values. The sheet stored the local clock time,
which a database would misread as UTC.

### `eventbrite_attendees` (replaces `Upcoming_Attendees_Raw`)

Match column: **`attendee_dedupe_key`**.

| Sheet column | Table column | Type | n8n value |
|---|---|---|---|
| Attendee Dedupe Key | `attendee_dedupe_key` | text, unique, required | `{{ $json.attendee_dedupe_key }}` |
| Attendee Unique Key | `attendee_unique_key` | text | `{{ $json.attendee_unique_key }}` |
| Master Event Key | `master_event_key` | text, required | `{{ $json.master_event_key }}` |
| Event ID | `eventbrite_event_id` | text | `{{ $json.event_id }}` |
| Event Name | `event_name` | text | `{{ $json.event_name }}` |
| Event Date | `event_date` | date (`yyyy-MM-dd`, London) | same expression as today |
| Event Time | `event_time` | time (`HH:mm`, London) | same expression as today |
| Attendee ID | `eventbrite_attendee_id` | text | `{{ $json.attendee_id }}` |
| Attendee Name | `attendee_name` | text | `{{ $json.attendee_name }}` |
| First Name | `first_name` | text | `{{ $json.first_name }}` |
| Attendee Email | `attendee_email` | text | `{{ $json.attendee_email }}` |
| Phone | `phone` | text | `{{ $json.attendee_phone \|\| '' }}` |
| Job Title | `job_title` | text | `{{ $json.job_title \|\| '' }}` |
| Status | `booking_status` | text | `{{ $json.attendee_status \|\| '' }}` |
| Zoom Link | `zoom_link` | text | `{{ $json.zoom_join_url \|\| '' }}` |
| Source Account | `source_account` | text | `{{ $json.source_account \|\| '' }}` |
| 1 day before event | `reminder_day_before_sent_at` | timestamp with time zone | **do not map** in the insert/update step |
| 2 hours before event | `reminder_two_hours_sent_at` | timestamp with time zone | **do not map** in the insert/update step |

The two reminder columns replace the sheet's `Yes` flags. They hold the time the
email was sent, and they are only ever set by the two reminder steps below. Leave
them out of the insert/update step, or every refresh would wipe them and the
reminders would be sent again.

`id`, `created_at` and `updated_at` are filled by the database. Do not send them.

## The six node changes

| # | Current node | Replace with |
|---|---|---|
| 1 | **Events Raw** (Sheets, Append or update) | Postgres → **Insert or update**, table `eventbrite_events`, match `master_event_key`, mapping above |
| 2 | **Attendees Raw** (Sheets, Append or update) | Postgres → **Insert or update**, table `eventbrite_attendees`, match `attendee_dedupe_key`, mapping above |
| 3 | **Attendees Raw1** (Sheets, Get rows) | Postgres → **Execute query** with the query below |
| 4 | **Update row in sheet** (sets `1 day before event`) | Postgres → **Execute query**: day-before update below |
| 5 | **Update row in sheet1** (sets `2 hours before event`) | Postgres → **Execute query**: two-hours update below |
| 6 | **Insert or update rows in a table** (old Postgres node, not connected) | Delete it; it is unused |

### Node 3: reading the attendees

This query returns the rows **with the sheet's column names**, so the two
`Code in JavaScript` nodes, both `If` nodes and both Gmail nodes keep working
without any change:

```sql
SELECT
  attendee_dedupe_key                        AS "Attendee Dedupe Key",
  attendee_unique_key                        AS "Attendee Unique Key",
  master_event_key                           AS "Master Event Key",
  eventbrite_event_id                        AS "Event ID",
  event_name                                 AS "Event Name",
  to_char(event_date, 'YYYY-MM-DD')          AS "Event Date",
  to_char(event_time, 'HH24:MI')             AS "Event Time",
  eventbrite_attendee_id                     AS "Attendee ID",
  attendee_name                              AS "Attendee Name",
  first_name                                 AS "First Name",
  attendee_email                             AS "Attendee Email",
  phone                                      AS "Phone",
  job_title                                  AS "Job Title",
  booking_status                             AS "Status",
  zoom_link                                  AS "Zoom Link",
  source_account                             AS "Source Account",
  CASE WHEN reminder_day_before_sent_at IS NULL THEN '' ELSE 'Yes' END AS "1 day before event",
  CASE WHEN reminder_two_hours_sent_at  IS NULL THEN '' ELSE 'Yes' END AS "2 hours before event"
FROM eventbrite_attendees
WHERE event_date >= CURRENT_DATE - 1
ORDER BY event_date, event_time, id;
```

The `WHERE` keeps it to today's and tomorrow's events and later, so the workflow
does not reread every past booking.

### Nodes 4 and 5: marking a reminder as sent

Node 4 (after "Send a message3", the day-before email):

```sql
UPDATE eventbrite_attendees
SET reminder_day_before_sent_at = now()
WHERE attendee_dedupe_key = $1;
```

Node 5 (after "Send a message4", the two-hours email):

```sql
UPDATE eventbrite_attendees
SET reminder_two_hours_sent_at = now()
WHERE attendee_dedupe_key = $1;
```

In both, set **Query Parameters** to the same dedupe key the sheet node used:

- Node 4: `{{ $('If').all()[$itemIndex].json['Attendee Dedupe Key'] }}`
- Node 5: `{{ $('If1').all()[$itemIndex].json['Attendee Dedupe Key'] }}`

Use the query parameter (`$1`). Never paste the key into the SQL text.

## Cutover order (important: avoids double reminders)

1. **Add, don't replace.** Add nodes 1 and 2 *next to* the two sheet-writing
   nodes, so every run writes both the sheet and the database. Leave the
   reminder path (nodes 3–5) on the sheet.
2. **Run in parallel for a few days.** We compare the sheet and the tables.
3. **Backfill.** We copy the current sheet into the tables, including the
   `Yes` flags. Rows already marked `Yes` get the import time as their sent time,
   so those reminders are never sent again.
4. **Switch the reminders.** Replace nodes 3, 4 and 5 with the database versions,
   straight after the backfill. Do not switch them before the backfill.
5. **Stop writing the sheet.** Remove the two sheet-writing nodes and delete node 6.
   Keep the sheet itself, read-only, as a backup for a few weeks.
