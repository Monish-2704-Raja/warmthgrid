import type { Metadata } from "next";
import { Suspense } from "react";
import { Messages } from "./Messages";

export const metadata: Metadata = { title: "Messages" };

export default function MessagesPage() {
  return (
    <Suspense>
      <Messages />
    </Suspense>
  );
}
