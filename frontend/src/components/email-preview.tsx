import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";

import { useEmailPreview } from "@/lib/queries";
import type { EmailPreviewInput } from "@/lib/queries";

const escapeHtml = (value: string) =>
  value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

// The Communication Centre's college layout and styles (event_emails.py / booking_email.layout there), so the
// preview looks like the email that arrives. The body is the server's fragment: escaped text and a few safe tags.
const STYLE = `
  body{margin:0;padding:20px 0;background:#F9F4EC;font-family:Arial,sans-serif}
  .card{max-width:560px;margin:auto;background:#fff;border-radius:8px;padding:30px}
  .logo{font-size:12px;font-weight:bold;letter-spacing:.1em;text-transform:uppercase;color:#6B6B6B}
  h2{margin:24px 0 16px;color:#241453;font-size:20px}
  p{margin:0 0 14px;color:#4C4C4C;font-size:15px;line-height:1.6}
  h3{margin:22px 0 10px;color:#241453;font-size:17px}
  ul,ol{margin:0 0 14px;padding-left:22px;color:#4C4C4C;font-size:15px;line-height:1.6}
  li{margin:0 0 6px}
  a{color:#241453}
  p.button{margin:14px 0 8px}
  p.button a{display:inline-block;background:#241453;color:#fff;text-decoration:none;font-weight:bold;
    font-size:15px;padding:12px 22px;border-radius:6px}
  p.note{color:#6B6B6B;font-size:13px;line-height:1.5}
  .sign{margin:24px 0 0}
  .sign p{margin:0;color:#222;font-size:14px;line-height:1.5}
  .sign a.blue{color:#1F4FD8}
  .sign a.plain{color:#222}
  .logos{display:flex;gap:6px;margin:8px 0 0}
  .logos img{display:block;height:120px;border:1px solid #E6E6E6;border-radius:6px;background:#fff}
`;

// The signature the Communication Centre adds to every recording email (email_signature.py there); the
// "Book an Appointment" link is set on that server.
const SIGNATURE =
  `<div class="sign"><p><strong>Best Regards,</strong></p><p>Sarah Smith</p><p>Business Developer</p>` +
  `<p>Contact: <em>+441622958772 or +441622958955</em></p>` +
  `<p>Address: 39 Maidstone Innovation Centre, Gidds Pond Way, Weavering, Maidstone ME14 5FY</p>` +
  `<p><em>Book a meeting with me to discuss this further, please use the following link</em>: ` +
  `<a class="plain">Book an Appointment</a></p>` +
  `<p>LinkedIn: <a class="blue">Kent Business College | LinkedIn</a></p>` +
  `<p>Website: <a class="blue">www.kentbusinesscollege.com</a></p>` +
  `<div class="logos"><img src="/images/email/kbc-crest.png" alt="Kent Business College">` +
  `<img src="/images/email/pmi-training-partner.png" alt="PMI Authorized Training Partner">` +
  `<img src="/images/email/cim-apprenticeship-provider.png" alt="CIM Accredited Apprenticeship Provider">` +
  `</div></div>`;

function documentFor(subject: string, firstName: string, html: string) {
  return (
    `<!doctype html><html><head><meta charset="utf-8"><style>${STYLE}</style></head><body><div class="card">` +
    `<div class="logo">Kent Business College</div><h2>${escapeHtml(subject || "Subject")}</h2>` +
    `<p>Hello ${escapeHtml(firstName)},</p>${html}${SIGNATURE}</div></body></html>`
  );
}

/** Waits until typing pauses before asking the server for a new preview. */
function useSettled<T>(value: T, delay = 400) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/** The email exactly as the server renders it for one person, with anything that stops it being sent. */
export function EmailPreview({
  input,
  showProblems = true,
}: {
  input: EmailPreviewInput | null;
  showProblems?: boolean;
}) {
  const key = JSON.stringify(input);
  const settledKey = useSettled(key);
  const settled = useMemo(
    () => (settledKey === "null" ? null : (JSON.parse(settledKey) as EmailPreviewInput)),
    [settledKey],
  );
  const preview = useEmailPreview(settled);
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(480);
  const data = preview.data;
  const srcDoc = data ? documentFor(data.subject, data.first_name, data.html) : "";

  const fit = () => {
    const body = frame.current?.contentDocument?.body;
    if (body) setHeight(Math.min(Math.max(body.scrollHeight + 8, 200), 2400));
  };

  if (!input) return null;
  return (
    <div className="space-y-2">
      {showProblems && data && data.problems.length > 0 ? (
        <div className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
          <p className="flex items-center gap-1.5 font-medium text-foreground">
            <AlertTriangle className="size-4 text-warning" /> Fix before sending
          </p>
          <ul className="mt-1 list-disc pl-5 text-muted-foreground">
            {data.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {preview.error ? (
        <p className="text-sm text-destructive">{(preview.error as Error).message}</p>
      ) : data ? (
        <iframe
          ref={frame}
          title="Email preview"
          // No scripts; same origin only so the frame's height can be read.
          sandbox="allow-same-origin"
          srcDoc={srcDoc}
          onLoad={fit}
          style={{ height }}
          className="w-full rounded-xl border border-border bg-[#F9F4EC]"
        />
      ) : (
        <div className="h-48 animate-pulse rounded-xl bg-muted" />
      )}
    </div>
  );
}
