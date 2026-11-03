# Event Attendance Hub — frontend

An operations tool for staff who call event registrants, record confirmation outcomes,
schedule call backs, track actual attendance and collect optional feedback. British
English throughout.

A static React single-page app (Vite, TanStack Router, TanStack Query, Tailwind, shadcn/ui)
served at https://events.kentbusinesscollege.net. All data comes from the Django API on the
same domain under `/api/v1/` (see `../backend/README.md`).

## Signing in

There is no sign-in page and no password. People open the hub from the Communication
Centre (agents: "Open event calls" on the Today page; directors: "Events dashboard"),
which sends them through `/api/v1/auth/enter/` with a one-time pass. The session is an
HttpOnly cookie; the app never stores who the user is. Without a session every page
leads to `/signed-out`, which points back to the Communication Centre.

## Who sees what

- **Agents:** My calls, Events and Call backs — only the events allocated to them whose
  confirmation window (two days before) or feedback window (after the event) is open.
- **Directors:** everything, plus Dashboard, People, Reports, Admin and event allocation
  (event page → ⋯ → Allocate agents).

The API enforces these rules; hiding pages in the app is only a convenience.

## Development

```bash
npm install
npm run dev        # http://localhost:8080, proxies /api to Django on :8000
npm run build      # type check + production build into dist/
```

Set `EVENTS_API_PROXY` to proxy to a different Django address. To get a session locally,
run `python manage.py make_entry_pass ...` in `../backend` and open the printed link.

## Deployment

nginx serves `dist/` for every path that is not a file (single-page app fallback) and
proxies `/api/` to the Django backend on the same domain, so the session cookie and CSRF
checks work without cross-site settings.
