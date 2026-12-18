import { WorkspaceGuard } from "@/features/workspaces/workspace-guard";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  return <WorkspaceGuard>{children}</WorkspaceGuard>;
}
