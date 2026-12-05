import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { Mail, Send } from "lucide-react";

import { ErrorState, LoadingRows } from "@/components/data-states";
import { EmailPreview } from "@/components/email-preview";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatDateTime } from "@/lib/domain";
import { useSendRecordingEmail, useSendTestRecordingEmail } from "@/lib/mutations";
import { useEmailTemplates, useRecordingEmail } from "@/lib/queries";
import type {
  EmailAudience,
  EmailGroup,
  EmailTemplateOption,
  RecordingEmailDraft,
  RecordingEmailPerson,
  RecordingEmailStatus,
} from "@/lib/queries";
import { cn } from "@/lib/utils";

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
          {person.sent_as ? ` (${person.sent_as})` : ""}
          {person.sent_at ? ` ${formatDateTime(person.sent_at)}` : ""}
        </span>
      </SoftBadge>
    );
  }
  if (person.reason) return <SoftBadge tone="neutral">{person.reason}</SoftBadge>;
  if (person.cancelled) return <SoftBadge tone="neutral">Cancelled in Eventbrite</SoftBadge>;
  return null;
}

/** Send the email being previewed to an address typed, to check how it arrives. Counts for nobody booked. */
function TestSend({
  eventId,
  draft,
  group,
  templateId,
  bookingId,
  url,
  passcode,
}: {
  eventId: string;
  draft: RecordingEmailDraft;
  group: EmailAudience;
  templateId?: string | undefined;
  bookingId?: string | undefined;
  url: string;
  passcode: string;
}) {
  const send = useSendTestRecordingEmail();
  const [address, setAddress] = useState("");
  const template = draft.templates.find((option) => option.id === templateId);
  const blocker = !template
    ? `Choose a template for the ${group} to test it.`
    : !template.ready
      ? "This template needs fixing first."
      : !url.trim()
        ? "Add the recording link."
        : !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address.trim())
          ? "Type the address to send the test to."
          : "";
  const submit = () => {
    if (blocker || send.isPending || !template) return;
    send.mutate({
      eventId,
      address: address.trim(),
      template: template.id,
      recording_url: url.trim(),
      passcode: passcode.trim(),
      ...(bookingId ? { booking_id: bookingId } : {}),
    });
  };
  return (
    <div className="space-y-2 rounded-xl border border-border p-3">
      <Label htmlFor="recording-test-address">Send a test of the {group} email</Label>
      <div className="flex gap-2">
        <Input
          id="recording-test-address"
          type="email"
          value={address}
          placeholder="name@example.com"
          autoComplete="off"
          onChange={(event) => setAddress(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              submit();
            }
          }}
        />
        <Button variant="outline" disabled={Boolean(blocker) || send.isPending} onClick={submit}>
          <Send className="size-4" />
          {send.isPending ? "Sending…" : "Send test"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {address.trim() && blocker
          ? blocker
          : "Only this address gets it, exactly as previewed. Nobody booked is marked as sent."}
      </p>
      {draft.tests.length ? (
        <ul className="space-y-1 text-xs">
          {draft.tests.map((test) => (
            <li key={test.id} className="flex flex-wrap items-center gap-2">
              <SoftBadge tone={STATUS[test.status].tone}>
                <span title={test.detail || undefined}>{STATUS[test.status].label}</span>
              </SoftBadge>
              <span className="text-foreground">{test.address}</span>
              <span className="text-muted-foreground">
                {test.subject} · {formatDateTime(test.sent_at ?? test.created_at)}
              </span>
              {test.status === "failed" && test.detail ? (
                <span className="w-full text-destructive">{test.detail}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

type Mode = "attended" | "absent" | "both";

const MODES: { key: Mode; label: string }[] = [
  { key: "attended", label: "Attended" },
  { key: "absent", label: "Absent" },
  { key: "both", label: "Both" },
];

const GROUPS: { key: EmailGroup; label: string; empty: string }[] = [
  { key: "attended", label: "Attended", empty: "Nobody here yet." },
  { key: "absent", label: "Absent", empty: "Nobody here yet." },
  {
    key: "unknown",
    label: "Not known yet",
    empty: "",
  },
];

const inMode = (mode: Mode, group: EmailGroup) =>
  group !== "unknown" && (mode === "both" || mode === group);

function GroupSwitch({
  value,
  disabled,
  onChange,
  name,
}: {
  value: EmailGroup;
  disabled: boolean;
  onChange: (value: EmailAudience) => void;
  name: string;
}) {
  return (
    <div
      className="flex shrink-0 overflow-hidden rounded-lg border border-border"
      role="group"
      aria-label={`Group for ${name}`}
    >
      {(["attended", "absent"] as const).map((key) => (
        <button
          key={key}
          type="button"
          disabled={disabled}
          aria-pressed={value === key}
          onClick={() => onChange(key)}
          className={cn(
            "px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-50",
            value === key
              ? key === "attended"
                ? "bg-success text-success-foreground"
                : "bg-primary text-primary-foreground"
              : "bg-card text-muted-foreground hover:bg-muted",
          )}
        >
          {key === "attended" ? "Attended" : "Absent"}
        </button>
      ))}
    </div>
  );
}

function TemplatePicker({
  audience,
  value,
  options,
  onChange,
}: {
  audience: EmailAudience;
  value: string;
  options: EmailTemplateOption[];
  onChange: (value: string) => void;
}) {
  const sorted = [...options].sort(
    (a, b) =>
      Number(b.audience === audience) - Number(a.audience === audience) ||
      a.name.localeCompare(b.name),
  );
  const chosen = options.find((option) => option.id === value);
  return (
    <div className="space-y-1.5">
      <Label>
        {audience === "attended" ? "Template for the attended" : "Template for the absent"}
      </Label>
      <Select value={value || undefined} onValueChange={onChange}>
        <SelectTrigger aria-label={`Template for the ${audience}`}>
          <SelectValue placeholder="Choose a template" />
        </SelectTrigger>
        <SelectContent>
          {sorted.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              {option.name}
              {option.ready ? "" : " (needs fixing)"}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {chosen && !chosen.ready ? (
        <p className="text-xs text-destructive">
          This template needs fixing on the Email templates page before it can be sent.
        </p>
      ) : null}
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
  const fullTemplates = useEmailTemplates();
  const [url, setUrl] = useState(draft.recording_url);
  const [passcode, setPasscode] = useState(draft.passcode);
  const [mode, setMode] = useState<Mode>("both");
  const [templates, setTemplates] = useState<Partial<Record<EmailAudience, string>>>(
    draft.suggested,
  );
  // The group each person is emailed as; moving someone changes this email only, not their attendance mark.
  const [groups, setGroups] = useState<Record<string, EmailGroup>>(() =>
    Object.fromEntries(draft.people.map((person) => [person.booking_id, person.group])),
  );
  const groupOf = (person: RecordingEmailPerson, from = groups): EmailGroup =>
    from[person.booking_id] ?? "unknown";
  const selectable = (person: RecordingEmailPerson, group: EmailGroup) =>
    person.can_send && group !== "unknown";
  const pick = (nextMode: Mode, nextGroups: Record<string, EmailGroup>) =>
    new Set(
      draft.people
        .filter(
          (person) =>
            selectable(person, groupOf(person, nextGroups)) &&
            !person.cancelled &&
            inMode(nextMode, groupOf(person, nextGroups)),
        )
        .map((person) => person.booking_id),
    );
  const [selected, setSelected] = useState<Set<string>>(() => pick("both", groups));

  const chooseMode = (next: Mode) => {
    setMode(next);
    setSelected(pick(next, groups));
  };
  const move = (person: RecordingEmailPerson, group: EmailAudience) => {
    const next = { ...groups, [person.booking_id]: group };
    setGroups(next);
    setSelected((previous) => {
      const updated = new Set(previous);
      if (person.can_send && inMode(mode, group)) updated.add(person.booking_id);
      else updated.delete(person.booking_id);
      return updated;
    });
  };
  const toggle = (id: string, on: boolean) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const chosen = draft.people.filter((person) => selected.has(person.booking_id));
  const count = (group: EmailAudience) =>
    chosen.filter((person) => groupOf(person) === group).length;
  const counts = { attended: count("attended"), absent: count("absent") };
  const needed = (["attended", "absent"] as const).filter((group) => counts[group] > 0);
  const option = (id?: string) => draft.templates.find((template) => template.id === id);
  const missing = needed.filter((group) => !option(templates[group]));
  const notReady = needed.filter(
    (group) => option(templates[group]) && !option(templates[group])!.ready,
  );
  const unknown = draft.people.filter((person) => groupOf(person) === "unknown" && person.can_send);
  const [previewGroup, setPreviewGroup] = useState<EmailAudience>("attended");
  const previewTemplate = fullTemplates.data?.templates.find(
    (template) => template.id === templates[previewGroup],
  );
  const previewPerson =
    chosen.find((person) => groupOf(person) === previewGroup) ??
    draft.people.find((person) => groupOf(person) === previewGroup);

  const blocker = !url.trim()
    ? "Add the recording link."
    : chosen.length === 0
      ? "Select at least one person."
      : missing.length
        ? `Choose a template for the ${missing.join(" and ")}.`
        : notReady.length
          ? `The ${notReady.join(" and ")} template needs fixing first.`
          : "";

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

          <div className="grid gap-3 sm:grid-cols-2">
            {(["attended", "absent"] as const).map((group) => (
              <TemplatePicker
                key={group}
                audience={group}
                value={templates[group] ?? ""}
                options={draft.templates}
                onChange={(value) => setTemplates((previous) => ({ ...previous, [group]: value }))}
              />
            ))}
          </div>
          {draft.templates.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No templates yet. Create them on the{" "}
              <Link to="/email-templates" className="font-medium text-primary underline">
                Email templates
              </Link>{" "}
              page.
            </p>
          ) : null}

          <Tabs
            value={previewGroup}
            onValueChange={(value) => setPreviewGroup(value as EmailAudience)}
          >
            <TabsList>
              <TabsTrigger value="attended">Attended email</TabsTrigger>
              <TabsTrigger value="absent">Absent email</TabsTrigger>
            </TabsList>
          </Tabs>
          {previewTemplate ? (
            <>
              <p className="text-xs text-muted-foreground">
                As {previewPerson ? previewPerson.name || "this person" : "a sample person"} will
                get it.
              </p>
              <EmailPreview
                input={{
                  subject: previewTemplate.subject,
                  body: previewTemplate.body,
                  event_id: eventId,
                  ...(previewPerson ? { booking_id: previewPerson.booking_id } : {}),
                  ...(url.trim() ? { recording_url: url.trim() } : {}),
                  passcode: passcode.trim(),
                }}
              />
            </>
          ) : (
            <p className="rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
              Choose a template for the {previewGroup} to see the email.
            </p>
          )}
          <TestSend
            eventId={eventId}
            draft={draft}
            group={previewGroup}
            templateId={templates[previewGroup]}
            bookingId={previewPerson?.booking_id}
            url={url}
            passcode={passcode}
          />
        </div>

        <div className="flex min-h-0 flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div
              className="flex overflow-hidden rounded-xl border border-border"
              role="group"
              aria-label="Who to email"
            >
              {MODES.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  aria-pressed={mode === item.key}
                  onClick={() => chooseMode(item.key)}
                  className={cn(
                    "px-4 py-2 text-sm font-medium transition-colors",
                    mode === item.key
                      ? "bg-primary text-primary-foreground"
                      : "bg-card text-muted-foreground hover:bg-muted",
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <p className="text-xs text-muted-foreground">
              {chosen.length} selected · {counts.attended} attended · {counts.absent} absent
            </p>
          </div>
          {unknown.length ? (
            <p className="rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-foreground">
              {unknown.length} {unknown.length === 1 ? "person has" : "people have"} no attendance
              yet. Put them in Attended or Absent to email them.
            </p>
          ) : null}
          <p className="text-xs text-muted-foreground">
            Under {draft.short_minutes} minutes in Zoom counts as absent. Moving someone changes
            this email only, not their attendance mark.
          </p>

          <div className="max-h-[560px] space-y-3 overflow-y-auto">
            {GROUPS.map((section) => {
              const people = draft.people.filter((person) => groupOf(person) === section.key);
              if (section.key === "unknown" && people.length === 0) return null;
              return (
                <section key={section.key} className="rounded-xl border border-border">
                  <h3 className="flex items-center justify-between border-b border-border bg-muted/40 px-3 py-2 text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground">
                    {section.label}
                    <span>{people.length}</span>
                  </h3>
                  {people.length === 0 ? (
                    <p className="px-3 py-3 text-xs text-muted-foreground">{section.empty}</p>
                  ) : (
                    <ul className="divide-y divide-border">
                      {people.map((person) => {
                        const group = groupOf(person);
                        return (
                          <li
                            key={person.booking_id}
                            className="flex items-center gap-3 px-3 py-2.5"
                          >
                            <Checkbox
                              checked={selected.has(person.booking_id)}
                              disabled={!selectable(person, group)}
                              aria-label={`Send to ${person.name}`}
                              onCheckedChange={(value) => toggle(person.booking_id, Boolean(value))}
                            />
                            <div className="min-w-0 flex-1">
                              <p className="truncate text-sm font-medium text-foreground">
                                {person.name || "Unnamed"}
                                {person.minutes ? (
                                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                                    {person.minutes} min in Zoom
                                  </span>
                                ) : null}
                              </p>
                              <p className="truncate text-xs text-muted-foreground">
                                {person.email || "No email"}
                                {group !== person.group
                                  ? " · moved"
                                  : person.group_reason
                                    ? ` · ${person.group_reason}`
                                    : ""}
                              </p>
                            </div>
                            <PersonStatus person={person} />
                            <GroupSwitch
                              value={group}
                              name={person.name}
                              disabled={!person.can_send}
                              onChange={(value) => move(person, value)}
                            />
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </section>
              );
            })}
          </div>
        </div>
      </div>
      <DialogFooter className="items-center gap-2 sm:justify-between">
        <p className="text-xs text-muted-foreground">
          {blocker ||
            "Sent by the Communication Centre from the office mailbox within about five minutes. Nobody gets the same recording twice."}
        </p>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={onDone}>
            Close
          </Button>
          <Button
            disabled={send.isPending || Boolean(blocker)}
            onClick={() =>
              send.mutate(
                {
                  eventId,
                  recording_url: url.trim(),
                  passcode: passcode.trim(),
                  templates: Object.fromEntries(needed.map((group) => [group, templates[group]!])),
                  recipients: chosen.map((person) => ({
                    booking_id: person.booking_id,
                    audience: groupOf(person) as EmailAudience,
                  })),
                },
                { onSuccess: () => setSelected(new Set()) },
              )
            }
          >
            <Send className="size-4" />
            {send.isPending ? "Sending…" : `Send to ${chosen.length}`}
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
      <DialogContent className="max-h-[94vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Mail className="size-5 text-primary" /> Email the recording
          </DialogTitle>
          <DialogDescription>
            Send the recording of {eventName} with a follow-up email: one template for the people
            who attended, another for those who missed it.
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
          The recording has not been emailed yet. Send it to the attended, the absent, or both, each
          with their own template.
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
