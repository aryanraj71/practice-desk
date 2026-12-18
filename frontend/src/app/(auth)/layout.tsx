import { Logo } from "@/components/app/logo";
import { FileText, LockKeyhole } from "lucide-react";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-screen bg-background lg:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)]">
      <div className="flex min-w-0 flex-col px-6 py-7 sm:px-12 lg:px-14">
        <header>
          <Logo className="text-lg [&_svg]:h-7 [&_svg]:w-7" />
        </header>
        <main className="flex flex-1 items-center justify-center py-12">
          <div className="auth-content w-full min-w-0 max-w-[420px]">{children}</div>
        </main>
        <footer className="flex items-center gap-2 text-xs text-muted-foreground">
          <LockKeyhole className="h-3.5 w-3.5 shrink-0" aria-hidden />
          Client documents are isolated by firm and workspace.
        </footer>
      </div>
      <aside className="hidden bg-[#172d45] text-white lg:flex lg:items-center lg:justify-center lg:px-12 xl:px-16">
        <AuthAside />
      </aside>
    </div>
  );
}

function AuthAside() {
  return (
    <div className="w-full max-w-[480px] py-16">
      <p className="text-sm font-medium text-[#a9c5e1]">For accounting practices</p>
      <h2 className="mt-4 text-[36px] font-semibold leading-[1.2] tracking-[-0.025em] xl:text-[40px]">
        Your client documents, in one place.
      </h2>
      <p className="mt-4 max-w-[410px] text-base leading-7 text-[#c4d3e2]">
        Organize invoices, agreements and notices. Review extracted figures and find answers backed by the original source documents.
      </p>
      <div className="mt-10 overflow-hidden rounded-xl bg-background text-foreground shadow-lg">
        <div className="flex items-center gap-3 border-b px-5 py-4">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent">
            <FileText className="h-5 w-5" aria-hidden />
          </span>
          <div>
            <p className="font-semibold">Invoice reconciliation</p>
            <p className="text-xs text-muted-foreground">INV-2041 · Example document</p>
          </div>
        </div>
        <div className="px-5 py-4">
          <dl className="space-y-3 text-sm">
            <div className="flex items-center justify-between gap-2">
              <dt className="text-muted-foreground">Calculated total</dt>
              <dd className="font-medium tnum">₹1,18,354.00</dd>
            </div>
            <div className="flex items-center justify-between gap-2">
              <dt className="text-muted-foreground">Printed total</dt>
              <dd className="font-medium tnum">₹1,18,534.00</dd>
            </div>
            <div className="flex items-center justify-between gap-2 border-t pt-3">
              <dt className="font-medium">Difference</dt>
              <dd className="font-semibold text-danger tnum">₹180.00</dd>
            </div>
          </dl>
        </div>
        <div className="flex items-center justify-between gap-3 border-t bg-subtle px-5 py-3 text-xs">
          <span className="text-muted-foreground">Source: page 1, totals block</span>
          <span className="font-medium text-danger">Mismatch detected</span>
        </div>
      </div>
    </div>
  );
}
