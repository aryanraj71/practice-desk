import type { Metadata } from "next";
import { OpsView } from "@/features/ops/ops-view";

export const metadata: Metadata = { title: "Operations" };

export default function OpsPage() {
  return <OpsView />;
}
