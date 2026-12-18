import { Spinner } from "@/components/ui/misc";

export function FullPageSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <Spinner className="h-5 w-5" />
    </div>
  );
}
