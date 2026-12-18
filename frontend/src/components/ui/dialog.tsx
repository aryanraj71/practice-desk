"use client";

import * as D from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;

export function DialogContent({ title, description, children, className, footer }: { title: string; description?: ReactNode; children?: ReactNode; className?: string; footer?: ReactNode }) {
  return (
    <D.Portal>
      <D.Overlay className="fixed inset-0 z-50 bg-foreground/25 animate-fade-in" />
      <D.Content
        className={cn(
          "fixed left-1/2 top-1/2 z-50 w-[calc(100vw-32px)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-xl border bg-background shadow-pop animate-scale-in focus:outline-none",
          className,
        )}
      >
        <div className="flex items-start justify-between gap-4 px-5 pb-1 pt-4">
          <div>
            <D.Title className="text-[15px] font-semibold">{title}</D.Title>
            {description ? <D.Description className="mt-1 text-sm text-muted-foreground">{description}</D.Description> : <D.Description className="sr-only">{title}</D.Description>}
          </div>
          <D.Close className="-mr-1 rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground" aria-label="Close">
            <X className="h-4 w-4" />
          </D.Close>
        </div>
        <div className="px-5 py-3">{children}</div>
        {footer ? <div className="flex justify-end gap-2 rounded-b-xl border-t bg-subtle px-5 py-3">{footer}</div> : null}
      </D.Content>
    </D.Portal>
  );
}
