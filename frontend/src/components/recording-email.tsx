import { useMemo, useState } from "react";
import { Mail, Send } from "lucide-react";

import { ErrorState, LoadingRows } from "@/components/data-states";
import { SoftBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { formatDateTime } from "@/lib/domain";
import { useSendRecordingEmail } from "@/lib/mutations";
import { useRecordingEmail } from "@/lib/queries";
import type {
  RecordingEmailDraft,
  RecordingEmailPerson,
  RecordingEmailStatus,
} from "@/lib/queries";

const STATUS: Record<
  RecordingEmailStatus,
  { label: string; tone: "success" | "info" | "warning" | "danger" }
> = {
  queued: { label: "Sending…", tone: "info" },
  sent: { label: "Sent", tone: "success" },
  dry_run: { label: "Recorded only (dry run)", tone: "warning" },
  failed: { label: "Not sent", tone: "danger" },
};

function PersonStatus({ person }: { person: RecordingEmailPerson }) {
  if (person.status) {
    const status = STATUS[person.status];
    return (
      <SoftBadge tone={status.tone}>
        <span title={person.detail || undefined}>
          {status.label}
          {person.sent_at ? ` ${formatDateTime(person.sent_at)}` : ""}
        </span>
      </SoftBadge>
    );
  }
  if (person.reason) return <SoftBadge tone="neutral">{person.reason}</SoftBadge>;
  if (person.cancelled) return <SoftBadge tone="neutral">Cancelled in Eventbrite</SoftBadge>;
  return null;
}

/** The email as the Communication Centre will send it, in the college template. */
function Preview({
  subject,
  message,
  url,
  passcode,
}: {
  subject: string;
  message: string;
  url: string;
  passcode: string;
}) {
  return (
    <div className="rounded-xl bg-[#F9F4EC] p-4">
      <div className="space-y-3 rounded-lg bg-white p-5 text-sm leading-relaxed text-[#4C4C4C]">
        <p className="text-xs font-semibold uppercase tracking-[0.1em] text-muted-foreground">
          Kent Business College
        </p>
        <h3 className="text-lg font-semibold text-[#241453]">{subject || "Subject"}</h3>
        <p>Hello [first name],</p>
        {message
          .split(/\n\s*\n/)
          .filter((part) => part.trim())
          .map((part, index) => (
            <p key={index} className="whitespace-pre-line">
              {part}
            </p>
          ))}
        <p>
          <span className="inline-block rounded-md bg-[#241453] px-5 py-2.5 font-semibold text-white">
            Watch the recording
          </span>
        </p>
        {passcode ? <p className="text-xs text-[#6B6B6B]">Passcode: {passcode}</p> : null}
        {!url ? <p className="text-xs text-destructive">Add the recording link above.</p> : null}
        <p>
          Kind regards,
          <br />
          The Events Team
          <br />
          Kent Business College
        </p>
      </div>
    </div>
  );
}

function Form({
  eventId,
  draft,
  onDone,
}: {
  eventId: string;
  draft: RecordingEmailDraft;
  onDone: () => void;
}) {
  const send = useSendRecordingEmail();
  const [url, setUrl] = useState(draft.recording_url);
  const [passcode, setPasscode] = useState(draft.passcode);
  const [subject, setSubject] = useState(draft.subject);
  const [message, setMessage] = useState(draft.message);
  const sendable = useMemo(() => draft.people.filter((person) => person.can_send), [draft.people]);
  // Everyone who can be sent it is ticked, except bookings cancelled in Eventbrite.
  const [selected, setSelected] = useState<Set<string>>(
    () =>
      new Set(sendable.filter((person) => !person.cancelled).map((person) => person.booking_id)),
  );
  const allSelected =
    sendable.length > 0 && sendable.every((person) => selected.has(person.booking_id));
  const toggle = (id: string, on: boolean) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  return (
    <>
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-[1fr_140px]">
            <div className="space-y-1.5">
              <Label htmlFor="recording-url">Recording link</Label>
              <Input
                id="recording-url"
                value={url}
                placeholder="https://us06web.zoom.us/rec/share/…"
                onChange={(event) => setUrl(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="recording-passcode">Passcode</Label>
              <Input
                id="recording-passcode"
                value={passcode}
                placeholder="If it has one"
                onChange={(event) => setPasscode(event.target.value)}
              />
            </div>
          </div>
          {draft.recording_url ? (
            <p className="-mt-2 text-xs text-muted-foreground">
              Filled in from the Zoom recording.
            </p>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="recording-subject">Subject</Label>
            <Input
              id="recording-subject"
              value={subject}
              maxLength={180}
              onChange={(event) => setSubject(event.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="recording-message">Message</Label>
            <Textarea
              id="recording-message"
              rows={7}
              value={message}
              maxLength={5000}
              onChange={(event) => setMessage(event.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Each email starts "Hello [first name]," and ends with the recording button and
              sign-off.
            </p>
          </div>
          <Preview subject={subject} message={message} url={url} passcode={passcode} />
        </div>

        <div className="flex min-h-0 flex-col">
          <div className="flex items-center justify-between gap-2 pb-2">
            <label className="flex items-center gap-2 text-sm font-medium">
              <Checkbox
                checked={allSelected}
                disabled={sendable.length === 0}
                onCheckedChange={(value) =>
                  setSelected(
                    value ? new Set(sendable.map((person) => person.booking_id)) : new Set(),
                  )
                }
              />
              Everyone booked ({selected.size} of {draft.people.length} selected)
            </label>
          </div>
          <ul className="max-h-[520px] divide-y divide-border overflow-y-auto rounded-xl border border-border">
            {draft.people.map((person) => (
              <li key={person.booking_id} className="flex items-center gap-3 px-3 py-2.5">
                <Checkbox
                  checked={selected.has(person.booking_id)}
                  disabled={!person.can_send}
                  aria-label={`Send to ${person.name}`}
                  onCheckedChange={(value) => toggle(person.booking_id, Boolean(value))}
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-foreground">
                    {person.name || "Unnamed"}
                    {person.attended ? (
                      <span className="ml-2 text-xs font-normal text-success">attended</span>
                    ) : null}
                  </p>
                  <p className="truncate text-xs text-muted-foreground">
                    {person.email || "No email"}
                  </p>
                </div>
                <PersonStatus person={person} />
              </li>
            ))}
          </ul>
        </div>
      </div>
      <DialogFooter className="items-center gap-2 sm:justify-between">
        <p className="text-xs text-muted-foreground">
          Sent by the Communication Centre from its Microsoft 365 mailbox within about five minutes.
          Nobody gets the same recording twice.
        </p>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={onDone}>
            Close
          </Button>
          <Button
            disabled={
              send.isPending ||
              selected.size === 0 ||
              !url.trim() ||
              !subject.trim() ||
              !message.trim()
            }
            onClick={() =>
              send.mutate(
                {
                  eventId,
                  subject,
                  message,
                  recording_url: url.trim(),
                  passcode: passcode.trim(),
                  booking_ids: [...selected],
                },
                { onSuccess: () => setSelected(new Set()) },
              )
            }
          >
            <Send className="size-4" />
            {send.isPending ? "Sending…" : `Send to ${selected.size}`}
          </Button>
        </div>
      </DialogFooter>
    </>
  );
}

/** "Email the recording": send the meeting recording link to everyone who booked (director only). */
export function RecordingEmailDialog({
  eventId,
  eventName,
  open,
  onOpenChange,
}: {
  eventId: string;
  eventName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const draft = useRecordingEmail(eventId, open);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Mail className="size-5 text-primary" /> Email the recording
          </DialogTitle>
          <DialogDescription>
            Send the recording of {eventName} to the people who booked it, whether or not they
            attended.
          </DialogDescription>
        </DialogHeader>
        {draft.isLoading ? (
          <LoadingRows rows={6} />
        ) : draft.error ? (
          <ErrorState message={(draft.error as Error).message} onRetry={() => draft.refetch()} />
        ) : draft.data ? (
          // Keyed by event so reopening starts from the saved state.
          <Form
            key={eventId}
            eventId={eventId}
            draft={draft.data}
            onDone={() => onOpenChange(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

/** Directors' summary on the Emails & Reminders tab: each recording email sent, and how many went. */
export function RecordingEmailSummary({
  eventId,
  onOpen,
}: {
  eventId: string;
  onOpen: () => void;
}) {
  const draft = useRecordingEmail(eventId);
  const batches = draft.data?.batches ?? [];
  return (
    <div className="rounded-xl border border-border bg-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Mail className="size-4 text-primary" /> Recording emails
        </p>
        <Button size="sm" onClick={onOpen}>
          <Send className="size-4" /> Email the recording
        </Button>
      </div>
      {draft.isLoading ? null : batches.length === 0 ? (
        <p className="mt-2 text-sm text-muted-foreground">
          The recording has not been emailed yet. Send it to everyone who booked, attended or not.
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-border text-sm">
          {batches.map((batch) => (
            <li key={batch.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
              <span className="font-medium text-foreground">{batch.subject}</span>
              <span className="text-xs text-muted-foreground">
                {formatDateTime(batch.created_at)} · {batch.created_by}
              </span>
              <span className="flex flex-wrap gap-1.5">
                {(Object.keys(STATUS) as RecordingEmailStatus[])
                  .filter((status) => batch.counts[status])
                  .map((status) => (
                    <SoftBadge key={status} tone={STATUS[status].tone}>
                      {batch.counts[status]} {STATUS[status].label.toLowerCase()}
                    </SoftBadge>
                  ))}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
