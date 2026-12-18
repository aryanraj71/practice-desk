import type { Metadata } from "next";
import { SignupForm } from "@/features/auth/signup-form";

export const metadata: Metadata = { title: "Create your practice" };

export default function SignupPage() {
  return <SignupForm />;
}
