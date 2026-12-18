import { Suspense } from "react";
import { DocumentInspector } from "@/features/documents/inspector/document-inspector";

export default function DocumentPage() {
  return (
    <Suspense>
      <DocumentInspector />
    </Suspense>
  );
}
