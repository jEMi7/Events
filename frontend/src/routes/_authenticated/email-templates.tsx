import { useMemo, useRef, useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { Archive, ArchiveRestore, Copy, FileText, Plus, Search } from "lucide-react";

import { PageHeader } from "@/components/app-shell";
import { EmptyState, ErrorState, LoadingRows } from "@/components/data-states";
import { EmailPreview } from "@/components/email-preview";
import { FilterChips } from "@/components/filter-chips";
import { SoftBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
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
import { Textarea } from "@/components/ui/textarea";
import { formatDateTime } from "@/lib/domain";
import { useSaveEmailTemplate } from "@/lib/mutations";
import type { EmailTemplateInput } from "@/lib/mutations";
import { useEmailTemplates } from "@/lib/queries";
import type { EmailAudience, EmailTemplate } from "@/lib/queries";

export const Route = createFileRoute("/_authenticated/email-templates")({
  head: () => ({ meta: [{ title: "Email templates — Event Attendance Hub" }] }),
  component: EmailTemplatesPage,
});

const AUDIENCE_LABEL: Record<EmailAudience, string> = {
  attended: "Attended",
  absent: "Absent",
};

const FIELD_HELP: { field: string; label: string }[] = [
  { field: "{first_name}", label: "First name" },
  { field: "{full_name}", label: "Full name" },
  { field: "{event_name}", label: "Event name" },
  { field: "{event_date}", label: "Event date" },
  { field: "{recording_button}", label: "Recording button" },
];

type Filter = "all" | EmailAudience | "fix" | "archived";
type Draft = EmailTemplateInput & { id?: string; archived?: boolean };

const EMPTY: Draft = {
  name: "",
  audience: "attended",
  match_words: "",
  subject: "",
  body: "Thank you for attending {event_name}.\n\n{recording_button}\n\n",
};

function EmailTemplatesPage() {
  const templates = useEmailTemplates();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Draft | null>(null);

  const all = useMemo(() => templates.data?.templates ?? [], [templates.data]);
  const shown = useMemo(() => {
    const words = search.trim().toLowerCase();
    return all.filter((template) => {
      if (filter === "archived" ? !template.archived : template.archived) return false;
      if (filter === "attended" || filter === "absent") {
        if (template.audience !== filter) return false;
      }
      if (filter === "fix" && template.problems.length === 0) return false;
      if (!words) return true;
      return [template.name, template.subject, template.match_words].some((value) =>
        value.toLowerCase().includes(words),
      );
    });
  }, [all, filter, search]);

  const live = all.filter((template) => !template.archived);
  const chips: { key: Filter; label: string; count: number }[] = [
    { key: "all", label: "All", count: live.length },
    {
      key: "attended",
      label: "Attended",
      count: live.filter((t) => t.audience === "attended").length,
    },
    { key: "absent", label: "Absent", count: live.filter((t) => t.audience === "absent").length },
    { key: "fix", label: "Needs fixing", count: live.filter((t) => t.problems.length > 0).length },
    { key: "archived", label: "Archived", count: all.length - live.length },
  ];

  return (
    <>
      <PageHeader
        title="Email templates"
        description="The follow-up emails sent with an event's recording: one for the people who attended, one for those who missed it."
        actions={
          <Button onClick={() => setEditing({ ...EMPTY })}>
            <Plus className="size-4" /> New template
          </Button>
        }
      />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <FilterChips value={filter} onChange={setFilter} options={chips} label="Show templates" />
        <div className="relative sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search name, subject or event words"
            className="pl-9"
            aria-label="Search templates"
          />
        </div>
      </div>

      {templates.isLoading ? (
        <LoadingRows rows={5} />
      ) : templates.error ? (
        <ErrorState
          message={(templates.error as Error).message}
          onRetry={() => templates.refetch()}
        />
      ) : shown.length === 0 ? (
        <EmptyState
          title={all.length === 0 ? "No templates yet" : "No templates match"}
          description={
            all.length === 0
              ? "Create one for the people who attended and one for those who missed the event."
              : "Try another filter or search."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left">
                {["Template", "For", "Event words", "Status", "Sent", "Last edited"].map(
                  (label) => (
                    <th
                      key={label}
                      className="whitespace-nowrap px-3 py-2.5 text-xs font-semibold uppercase tracking-[0.08em] text-muted-foreground"
                    >
                      {label}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {shown.map((template) => (
                <tr
                  key={template.id}
                  className="cursor-pointer hover:bg-muted/50"
                  onClick={() => setEditing(toDraft(template))}
                >
                  <td className="px-3 py-2.5">
                    <p className="font-medium text-foreground">{template.name}</p>
                    <p className="max-w-md truncate text-xs text-muted-foreground">
                      {template.subject}
                    </p>
                  </td>
                  <td className="px-3 py-2.5">
                    <SoftBadge tone={template.audience === "attended" ? "success" : "info"}>
                      {AUDIENCE_LABEL[template.audience]}
                    </SoftBadge>
                  </td>
                  <td className="px-3 py-2.5 text-muted-foreground">
                    {template.match_words || "—"}
                  </td>
                  <td className="px-3 py-2.5">
                    {template.archived ? (
                      <SoftBadge tone="neutral">Archived</SoftBadge>
                    ) : template.problems.length ? (
                      <SoftBadge tone="warning">
                        <span title={template.problems.join("\n")}>
                          Needs fixing ({template.problems.length})
                        </span>
                      </SoftBadge>
                    ) : (
                      <SoftBadge tone="success">Ready</SoftBadge>
                    )}
                  </td>
                  <td className="px-3 py-2.5 text-muted-foreground">{template.uses}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs text-muted-foreground">
                    {template.updated_at ? formatDateTime(template.updated_at) : "—"}
                    {template.updated_by ? ` · ${template.updated_by}` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editing ? (
        <TemplateEditor
          key={editing.id ?? `new-${editing.name}`}
          initial={editing}
          onClose={() => setEditing(null)}
          onDuplicate={(draft) => setEditing(draft)}
        />
      ) : null}
    </>
  );
}

function toDraft(template: EmailTemplate): Draft {
  return {
    id: template.id,
    name: template.name,
    audience: template.audience,
    match_words: template.match_words,
    subject: template.subject,
    body: template.body,
    archived: template.archived,
  };
}

function TemplateEditor({
  initial,
  onClose,
  onDuplicate,
}: {
  initial: Draft;
  onClose: () => void;
  onDuplicate: (draft: Draft) => void;
}) {
  const save = useSaveEmailTemplate();
  const [draft, setDraft] = useState<Draft>(initial);
  const body = useRef<HTMLTextAreaElement>(null);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    setDraft((previous) => ({ ...previous, [key]: value }));
  const changed = (["name", "audience", "match_words", "subject", "body"] as const).some(
    (key) => draft[key] !== initial[key],
  );

  const insert = (text: string) => {
    const area = body.current;
    const start = area?.selectionStart ?? draft.body.length;
    const end = area?.selectionEnd ?? draft.body.length;
    const next = draft.body.slice(0, start) + text + draft.body.slice(end);
    set("body", next);
    requestAnimationFrame(() => {
      area?.focus();
      area?.setSelectionRange(start + text.length, start + text.length);
    });
  };

  const submit = () => {
    const { id, archived: _archived, ...fields } = draft;
    save.mutate(id ? { id, ...fields } : fields, {
      onSuccess: (template) => {
        if (!id) setDraft(toDraft(template));
        onClose();
      },
    });
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[94vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileText className="size-5 text-primary" />
            {draft.id ? draft.name || "Template" : "New template"}
          </DialogTitle>
          <DialogDescription>
            Each email starts "Hello [first name]," and ends with Sarah Smith's signature and the
            college logos.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-5 lg:grid-cols-2">
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-[1fr_160px]">
              <div className="space-y-1.5">
                <Label htmlFor="template-name">Name</Label>
                <Input
                  id="template-name"
                  value={draft.name}
                  maxLength={120}
                  placeholder="PMP with AI – Attended"
                  onChange={(event) => set("name", event.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label>For people who</Label>
                <Select
                  value={draft.audience}
                  onValueChange={(value) => set("audience", value as EmailAudience)}
                >
                  <SelectTrigger aria-label="Who it is for">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="attended">Attended</SelectItem>
                    <SelectItem value="absent">Were absent</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="template-words">Event words</Label>
              <Input
                id="template-words"
                value={draft.match_words}
                maxLength={500}
                placeholder="PMP, Project Management Professional"
                onChange={(event) => set("match_words", event.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                Separated by commas. An event whose name contains one of them gets this template
                chosen for it.
              </p>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="template-subject">Subject</Label>
              <Input
                id="template-subject"
                value={draft.subject}
                maxLength={180}
                onChange={(event) => set("subject", event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Label htmlFor="template-body">Email</Label>
                <div className="flex flex-wrap gap-1">
                  {FIELD_HELP.map((item) => (
                    <Button
                      key={item.field}
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-7 px-2 text-xs"
                      title={`Insert ${item.field}`}
                      onClick={() =>
                        insert(
                          item.field === "{recording_button}"
                            ? `\n\n${item.field}\n\n`
                            : item.field,
                        )
                      }
                    >
                      {item.label}
                    </Button>
                  ))}
                </div>
              </div>
              <Textarea
                id="template-body"
                ref={body}
                rows={18}
                value={draft.body}
                maxLength={10000}
                className="font-mono text-[13px] leading-relaxed"
                onChange={(event) => set("body", event.target.value)}
              />
              <details className="rounded-lg border border-border p-3 text-xs text-muted-foreground">
                <summary className="cursor-pointer font-medium text-foreground">Formatting</summary>
                <ul className="mt-2 space-y-1">
                  <li>A blank line starts a new paragraph.</li>
                  <li>
                    <code># Enrolment steps</code> is a heading.
                  </li>
                  <li>
                    <code>- item</code> is a bullet; <code>1. item</code> is a numbered step.
                  </li>
                  <li>
                    <code>**words**</code> are bold.
                  </li>
                  <li>
                    <code>[Sign the Agreement](https://…)</code> is a link.
                  </li>
                  <li>
                    <code>{"{recording_button}"}</code> on its own line places the "Watch the
                    recording" button and passcode; without it they go at the end.
                  </li>
                </ul>
              </details>
            </div>
          </div>

          <div className="space-y-2">
            <p className="text-sm font-medium text-foreground">Preview (sample person and event)</p>
            <EmailPreview input={{ subject: draft.subject, body: draft.body }} />
          </div>
        </div>

        <DialogFooter className="items-center gap-2 sm:justify-between">
          <div className="flex gap-2">
            {draft.id ? (
              <>
                <Button
                  variant="outline"
                  onClick={() =>
                    onDuplicate({
                      ...EMPTY,
                      name: `${draft.name} (copy)`.slice(0, 120),
                      audience: draft.audience === "attended" ? "absent" : "attended",
                      match_words: draft.match_words,
                      subject: draft.subject,
                      body: draft.body,
                    })
                  }
                >
                  <Copy className="size-4" /> Duplicate
                </Button>
                <Button
                  variant="outline"
                  disabled={save.isPending}
                  onClick={() =>
                    save.mutate(
                      { id: draft.id!, archived: !draft.archived },
                      { onSuccess: onClose },
                    )
                  }
                >
                  {draft.archived ? (
                    <>
                      <ArchiveRestore className="size-4" /> Restore
                    </>
                  ) : (
                    <>
                      <Archive className="size-4" /> Archive
                    </>
                  )}
                </Button>
              </>
            ) : null}
          </div>
          <div className="flex gap-2">
            <Button variant="ghost" onClick={onClose}>
              Close
            </Button>
            <Button
              disabled={
                save.isPending ||
                (draft.id !== undefined && !changed) ||
                !draft.name.trim() ||
                !draft.subject.trim() ||
                !draft.body.trim()
              }
              onClick={submit}
            >
              {save.isPending ? "Saving…" : draft.id ? "Save changes" : "Create template"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
