# 03 — Access control

## 1. Role matrix

✔ = allowed, ✖ = `403 forbidden`, ⊘ = workspace not visible ⇒ `404 not_found`.

| Action | owner | admin | accountant | client |
|--------|:-----:|:-----:|:----------:|:------:|
| See firm, members, invitations, `/firm/ops` | ✔ | ✔ | ✖ | ✖ |
| Invite members / change roles / remove members | ✔ | ✔ ¹ | ✖ | ✖ |
| Create workspace | ✔ | ✔ | ✖ | ✖ |
| Assign / unassign accountants | ✔ | ✔ | ✖ | ✖ |
| List workspaces | all in firm | all in firm | assigned only | own only |
| Upload documents | ✔ | ✔ | assigned ws | own ws |
| View documents, pages, images, original file | ✔ | ✔ | assigned ws | own ws |
| View extraction / export JSON | ✔ | ✔ | assigned ws | own ws |
| Retry a failed document | ✔ | ✔ | assigned ws | own ws |
| Delete document | ✔ | ✔ | assigned ws | ✖ ² |
| Chat + search | ✔ | ✔ | assigned ws | own ws |
| Read a chat session | own sessions | own sessions | own sessions | own sessions |

¹ Admins cannot demote or remove the last owner. ² Clients may upload and chat but have no admin or
destructive actions.

Visibility function (single place, used by every workspace-scoped route):

```text
visible(ws, caller) :=
    ws.firm_id = session.active_firm_id                     -- also enforced by RLS
AND ( caller.role IN ('owner','admin')
   OR caller.role = 'accountant' AND EXISTS (workspace_assignments WHERE workspace_id = ws.id AND user_id = caller.id)
   OR caller.role = 'client'     AND caller.client_workspace_id = ws.id )
AND ws.archived_at IS NULL
```

## 2. Check sequence per request

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant N as Next.js proxy
    participant A as FastAPI
    participant DB as Postgres
    B->>N: GET or POST /api/workspaces/WS/... with cookie pd_session
    N->>A: same request, server-side rewrite
    A->>DB: system_tx: session by sha256(token), not revoked, not expired
    alt no or invalid session
        A-->>B: 401 unauthenticated
    end
    A->>A: non-GET: X-CSRF-Token equals session.csrf_token, constant-time
    alt mismatch
        A-->>B: 403 csrf_failed
    end
    A->>DB: rate limit bucket increment
    A->>DB: membership for (session.active_firm_id, user) still exists
    alt membership gone
        A-->>B: 403 no_active_firm
    end
    A->>A: role gate for the endpoint
    alt role not allowed
        A-->>B: 403 forbidden
    end
    A->>DB: tenant_tx(active_firm): workspace WS visible to caller?
    alt not visible or other firm or unknown
        A-->>B: 404 not_found
    end
    A->>DB: object belongs to WS? doc.workspace_id = WS, session.user_id = caller
    alt no
        A-->>B: 404 not_found
    end
    A->>DB: query with workspace_id filter, RLS active
    A-->>B: 200 data
```

Ordering matters: authentication and CSRF happen before any tenant lookup, and visibility is checked
**before** role-specific `403`s on workspace-scoped resources, so an invisible workspace always yields
`404` regardless of the action requested.

## 3. Firm switch

| Step | Rule |
|------|------|
| 1 | `POST /api/auth/switch-firm {firm_id}` with CSRF header |
| 2 | Look up membership `(firm_id, user_id)`; none ⇒ `404 not_found` |
| 3 | Update `sessions.active_firm_id`; write `audit_log` `firm_switched` in the **new** firm |
| 4 | Return `Me`; the frontend clears all cached queries and chat state and routes to the firm's workspace list |
| 5 | Every later request runs in `tenant_tx(new firm)`; nothing from the old firm is reachable |

Signup never joins an existing firm: it creates a new firm and an `owner` membership. Joining is only
through an invitation whose token hash, firm, email and expiry are checked; accepting it creates exactly
the invited role (and, for `client`, binds `client_workspace_id`).

## 4. Client-user restrictions

| Restriction | Enforcement |
|-------------|-------------|
| One workspace only | `memberships.client_workspace_id`, composite FK to same firm |
| No firm admin | Role gate on `/firm/*`, `/workspaces` POST, assignments |
| No delete | Role gate (`403 forbidden`); retry of a failed upload is allowed |
| Chat context private | Chat sessions are per user; list/read filters by `user_id` |
| Switching clients resets context | Chat sessions belong to one workspace; the UI never reuses a session id across workspaces, and the API returns `404` if it is tried |

## 5. Citation link: authorised vs denied

A citation renders as a deep link
`/w/{ws}/documents/{doc}?page={page_no}&hl={x0},{y0},{x1},{y1}`. Opening it is a fresh,
fully authorised request; the link itself carries no capability.

```mermaid
sequenceDiagram
    autonumber
    participant ASHA as Asha, assigned to Juniper
    participant RAVI as Ravi, same firm, not assigned
    participant NS as Northstar owner, other firm
    participant API as FastAPI
    participant DB as Postgres with RLS
    ASHA->>API: GET /api/workspaces/JUNIPER/documents/DOC/pages/3/image
    API->>DB: tenant_tx(Ledgerline): visible(JUNIPER, Asha)? assignment exists
    DB-->>API: yes, DOC in JUNIPER
    API-->>ASHA: 200 image/png, viewer highlights hl box on page 3
    RAVI->>API: GET same URL
    API->>DB: tenant_tx(Ledgerline): visible(JUNIPER, Ravi)? no assignment
    API-->>RAVI: 404 not_found
    NS->>API: GET same URL
    API->>DB: tenant_tx(Northstar): workspace JUNIPER
    DB-->>API: 0 rows, RLS hides other firm
    API-->>NS: 404 not_found
```

Both denials return the same `404` body, so neither user can learn that the document exists. The same
rule covers `/file`, `/extraction`, `/export.json`, `/pages`, chat sessions and `/search`.
