import { Suspense } from "react";
import { ChatTab } from "@/features/chat/chat-tab";

export default function WorkspaceChatPage() {
  return (
    <Suspense>
      <ChatTab />
    </Suspense>
  );
}
