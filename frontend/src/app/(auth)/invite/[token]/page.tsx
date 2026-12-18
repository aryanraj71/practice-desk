import type { Metadata } from "next";
import { AcceptInvite } from "@/features/auth/accept-invite";

export const metadata: Metadata = { title: "Accept invitation", referrer: "no-referrer" };

export default function InvitePage() {
  return <AcceptInvite />;
}
