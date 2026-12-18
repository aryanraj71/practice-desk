"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { ArrowUp, MessageSquare, MessagesSquare, Plus, Sparkles } from "lucide-react";
import { useAsk, useCreateSession, useMessages, useSessions } from "./hooks";
import { AnswerCard } from "./answer-card";
import { SourcesPanel } from "./sources-panel";
import { useDocuments } from "@/features/documents/hooks";
import { WorkspaceHeader } from "@/features/workspaces/workspace-header";
import { useMe } from "@/features/auth/session";
import type { ChatMessage, Citation } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { NativeSelect, Textarea } from "@/components/ui/input";
import { Avatar, Kbd } from "@/components/ui/misc";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState, InlineError } from "@/components/ui/states";
import { cn, relativeTime } from "@/lib/utils";

const SUGGESTIONS = [
  "Who is the seller and what is their GSTIN?",
  "Does the invoice total match the line items?",
  "What are the payment terms in the agreement?",
  "Which documents mention a manufacturer?",
];

export function ChatTab() {
  const { ws } = useParams<{ ws: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const sid = search.get("s");
  const sessions = useSessions(ws);
  const setSid = (id: string | null) => router.replace(id ? `${pathname}?s=${encodeURIComponent(id)}` : pathname, { scroll: false });

  return (
    <div className="flex h-full flex-col">
      <WorkspaceHeader />
      <div className="flex min-h-0 flex-1">
        <aside className="flex w-[240px] shrink-0 flex-col border-r" aria-label="Conversations">
          <div className="p-3">
            <Button className="w-full justify-start" onClick={() => setSid(null)}><Plus /> New conversation</Button>
          </div>
          <div className="px-4 pb-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Your conversations</div>
          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 scroll-thin">
            {sessions.isPending ? (
              <div className="space-y-2 px-2 pt-1">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
            ) : sessions.isError ? (
              <p className="px-2 text-xs text-muted-foreground">Couldn&apos;t load conversations.</p>
            ) : sessions.data.length === 0 ? (
              <p className="px-2 text-xs text-muted-foreground">No conversations yet for this client.</p>
            ) : (
              <ul className="space-y-px">
                {sessions.data.map((s) => (
                  <li key={s.id}>
                    <button
                      type="button"
                      onClick={() => setSid(s.id)}
                      aria-current={sid === s.id ? "true" : undefined}
                      className={cn("w-full rounded-md px-2 py-1.5 text-left transition-colors", sid === s.id ? "bg-muted" : "hover:bg-subtle")}
                    >
                      <span className="block truncate text-sm">{s.title || "Untitled conversation"}</span>
                      <span className="block text-2xs text-muted-foreground">{relativeTime(s.updated_at)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>
        {/* Keyed by session so switching conversations never carries UI state across. */}
        <Conversation key={`${ws}:${sid ?? "new"}`} wsId={ws} sid={sid} onCreated={setSid} />
      </div>
    </div>
  );
}

function Conversation({ wsId, sid, onCreated }: { wsId: string; sid: string | null; onCreated: (id: string) => void }) {
  const me = useMe();
  const messages = useMessages(wsId, sid);
  const docs = useDocuments(wsId);
  const createSession = useCreateSession(wsId);
  const ask = useAsk(wsId);
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<string>("all");
  const [pendingQ, setPendingQ] = useState<string | null>(null);
  const [active, setActive] = useState<{ msgId: string; n: number | null } | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const readyDocs = useMemo(() => (docs.data ?? []).filter((d) => d.status === "ready"), [docs.data]);
  const list: ChatMessage[] = useMemo(() => messages.data ?? [], [messages.data]);

  // Default the sources panel to the latest answer.
  const latestAssistant = [...list].reverse().find((m) => m.role === "assistant" && m.answer);
  const activeMsg = active ? list.find((m) => m.id === active.msgId) : latestAssistant;
  const citations: Citation[] = activeMsg?.answer?.citations ?? [];
  const [panelOpen, setPanelOpen] = useState(true);

  useEffect(() => { bottomRef.current?.scrollIntoView({ block: "end" }); }, [list.length, pendingQ]);

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    const q = question.trim();
    if (!q || pendingQ) return;
    setPendingQ(q);
    setQuestion("");
    try {
      let sessionId = sid;
      if (!sessionId) {
        const s = await createSession.mutateAsync(q.length > 70 ? `${q.slice(0, 67)}…` : q);
        sessionId = s.id;
      }
      const res = await ask.mutateAsync({ sessionId, question: q, document_id: scope === "all" ? undefined : scope });
      setActive({ msgId: res.assistant_message.id, n: null });
      setPanelOpen(true);
      if (!sid) onCreated(sessionId);
    } catch {
      setQuestion(q);
    } finally {
      setPendingQ(null);
      inputRef.current?.focus();
    }
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit(); }
  };

  const cite = (msgId: string) => (n: number) => { setActive({ msgId, n }); setPanelOpen(true); };
  const error = createSession.error ?? ask.error;

  return (
    <>
      <section className="flex min-w-0 flex-1 flex-col" aria-label="Conversation">
        <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
          <div className="mx-auto max-w-3xl px-6 py-6">
            {sid && messages.isPending ? (
              <div className="space-y-4"><Skeleton className="h-5 w-1/2" /><Skeleton className="h-24 w-full" /></div>
            ) : sid && messages.isError ? (
              <ErrorState error={messages.error} onRetry={() => void messages.refetch()} />
            ) : list.length === 0 && !pendingQ ? (
              <EmptyState
                icon={MessagesSquare}
                title="Ask about this client's documents"
                description={readyDocs.length === 0
                  ? "No documents are ready yet. Answers only use documents that have finished processing."
                  : `Answers are grounded in ${readyDocs.length} ready document${readyDocs.length === 1 ? "" : "s"} and cite the exact page. If something isn't in them, you'll be told.`}
                action={readyDocs.length > 0 ? (
                  <div className="flex max-w-lg flex-wrap justify-center gap-2">
                    {SUGGESTIONS.map((s) => (
                      <button key={s} type="button" onClick={() => { setQuestion(s); inputRef.current?.focus(); }} className="rounded-full border bg-background px-3 py-1 text-xs text-muted-foreground hover:border-input hover:text-foreground">
                        {s}
                      </button>
                    ))}
                  </div>
                ) : null}
              />
            ) : (
              <ol className="space-y-6">
                {list.map((m) => (
                  <li key={m.id}>
                    {m.role === "user" ? (
                      <div className="flex items-start gap-3">
                        <Avatar name={me.user.full_name} className="mt-0.5" />
                        <p className="whitespace-pre-wrap pt-0.5 text-sm font-medium">{m.content}</p>
                      </div>
                    ) : (
                      <div className={cn("flex items-start gap-3")}>
                        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-foreground text-background" aria-hidden><Sparkles className="h-3 w-3" /></span>
                        <div className={cn("min-w-0 flex-1 rounded-lg border p-4", activeMsg?.id === m.id && panelOpen && "border-accent/40")}>
                          {m.answer ? (
                            <AnswerCard answer={m.answer} wsId={wsId} activeN={activeMsg?.id === m.id ? active?.n ?? null : null} onCite={cite(m.id)} />
                          ) : (
                            <p className="whitespace-pre-wrap text-sm">{m.content}</p>
                          )}
                        </div>
                      </div>
                    )}
                  </li>
                ))}
                {pendingQ ? (
                  <>
                    <li className="flex items-start gap-3">
                      <Avatar name={me.user.full_name} className="mt-0.5" />
                      <p className="whitespace-pre-wrap pt-0.5 text-sm font-medium">{pendingQ}</p>
                    </li>
                    <li className="flex items-start gap-3" aria-live="polite">
                      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-foreground text-background" aria-hidden><Sparkles className="h-3 w-3" /></span>
                      <div className="min-w-0 flex-1 space-y-2 rounded-lg border p-4">
                        <p className="text-xs text-muted-foreground">Searching this client&apos;s indexed documents…</p>
                        <Skeleton className="h-3.5 w-11/12" /><Skeleton className="h-3.5 w-3/4" />
                      </div>
                    </li>
                  </>
                ) : null}
              </ol>
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        <form onSubmit={submit} className="border-t bg-background px-6 py-3">
          <div className="mx-auto max-w-3xl space-y-2">
            <InlineError error={error} />
            <div className="rounded-lg border bg-background shadow-xs focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20">
              <Textarea
                ref={inputRef}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={onKeyDown}
                rows={2}
                maxLength={2000}
                placeholder="Ask a question about this client's documents"
                aria-label="Question"
                className="resize-none border-0 shadow-none focus-visible:ring-0"
              />
              <div className="flex items-center justify-between gap-3 border-t px-2 py-1.5">
                <div className="flex min-w-0 items-center gap-2">
                  <label htmlFor="scope" className="shrink-0 text-xs text-muted-foreground">Scope</label>
                  <div className="w-64 max-w-full">
                    <NativeSelect id="scope" value={scope} onChange={(e) => setScope(e.target.value)} className="h-7 text-xs">
                      <option value="all">All ready documents ({readyDocs.length})</option>
                      {readyDocs.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
                    </NativeSelect>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="hidden text-2xs text-muted-foreground md:inline"><Kbd>Enter</Kbd> to send · <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd> new line</span>
                  <Button type="submit" variant="primary" size="icon-sm" disabled={!question.trim()} loading={!!pendingQ} aria-label="Send question">
                    {pendingQ ? null : <ArrowUp />}
                  </Button>
                </div>
              </div>
            </div>
          </div>
        </form>
      </section>

      {panelOpen && activeMsg?.answer ? (
        <SourcesPanel
          citations={citations}
          wsId={wsId}
          activeN={active?.msgId === activeMsg.id ? active.n : null}
          onSelect={(n) => setActive({ msgId: activeMsg.id, n })}
          onClose={() => setPanelOpen(false)}
        />
      ) : activeMsg?.answer ? (
        <div className="border-l p-2">
          <Button variant="ghost" size="sm" onClick={() => setPanelOpen(true)}><MessageSquare /> Sources</Button>
        </div>
      ) : null}
    </>
  );
}
