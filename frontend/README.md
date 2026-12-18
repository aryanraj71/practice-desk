# Practice Desk — frontend

Next.js 15 (App Router) · TypeScript (strict) · Tailwind CSS · Radix primitives · TanStack Query · Geist (self-hosted via the `geist` package).

## Run

```bash
cp .env.example .env          # BACKEND_URL=http://127.0.0.1:8000 (server-side only)
npm ci
npm run dev                   # http://localhost:3000
```

Production:

```bash
BACKEND_URL=http://api:8000 npm run build   # rewrites are resolved at build time
npm start                                   # or: node .next/standalone/server.js
```

`output: "standalone"` — for a container copy `.next/standalone`, `.next/static` → `.next/standalone/.next/static`, and `public/`.
**`BACKEND_URL` must be set when running `next build`** (Next.js bakes rewrites into the routes manifest); pass it as a Docker build arg.

Checks: `npm run lint` (ESLint, zero warnings) · `npm run typecheck` · `npm run build`.

## Security model

- The browser only calls same-origin `/api/*`; `next.config.ts` rewrites to `BACKEND_URL` on the server. No `NEXT_PUBLIC_*` vars, no keys, no third-party requests (fonts are bundled).
- Session is the backend's httpOnly `pd_session` cookie. The CSRF token from `/api/auth/me` / login / signup is held in memory only and sent as `X-CSRF-Token` on every non-GET. Any 401 clears client state and redirects to `/login?next=…` (`next` is validated as a same-origin relative path).
- No `dangerouslySetInnerHTML` (enforced by ESLint). Chat answers are plain text; `[n]` markers are parsed into React buttons, and only markers that match a returned citation become links.
- Security headers on every response: CSP (`default-src 'self'`, `img-src 'self' data: blob:`, `frame-ancestors 'none'`, `object-src 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`; `poweredByHeader: false`.
- 404 and 403 for a workspace or document render one neutral “doesn't exist or you don't have access” state, so whether it exists is never revealed. Error boundaries never show raw error text.

## Structure

```
src/
  app/                    routes only (thin)
    (auth)/login, signup, invite/[token]
    (app)/clients, team, ops, w/[ws] (documents), w/[ws]/chat, w/[ws]/team, w/[ws]/documents/[doc]
  components/ui/          hand-built primitives (button, input, dialog, dropdown, tabs, table, badge, toast…)
  components/app/         shell: sidebar (firm switcher + client list), topbar (Firm › Client breadcrumb, user/role)
  features/<domain>/      hooks.ts (React Query) + views: auth, workspaces, documents (+ inspector), chat, team, ops
  lib/api.ts              typed client + ApiError; lib/types.ts DTOs that mirror CONTRACT.md; lib/query-keys.ts
```

Every workspace-scoped query key starts with `["ws", wsId]`, and the workspace subtree is keyed by `wsId`. Switching clients remounts it, so no chat or UI state carries over. Switching firms clears the whole query cache.

## Notable UX

- Documents: drag-and-drop multi-upload, split into server-sized batches. Shows each file's outcome (accepted, duplicate with a link to the existing copy, or rejected with the reason) and the limits in use. Status badges show the processing stage and the failure stage with the error. Failed documents get a Retry button. The list polls every 2 s while anything is queued or processing.
- Inspector: `?page=N&hl=x0,y0,x1,y1` deep links (used by chat citations). Bboxes are drawn as percentages of page width and height, with toggleable layers for line items, fields, warnings and handwriting. Tabs: Structured (field status chips + confidence; a missing value shows as “—”, never 0; the reconciliation card reports and never corrects), Parties, Transcription, Review, Raw JSON, Timeline.
- Chat: sessions per workspace, deep-linkable with `?s=<id>`. Scope is either all ready documents or one document. Answers show citation chips, a Sources panel that highlights each quote inside its context, party fact cards (role, name, GSTIN), a callout when documents conflict, and a neutral “Not found in the indexed documents” state. Each answer carries a meta row: cache hit/miss/bypass, index version, model and latency.
