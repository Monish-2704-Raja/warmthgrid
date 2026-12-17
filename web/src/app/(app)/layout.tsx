import { AppShell } from "@/components/shell/AppShell";
import { SessionGate } from "@/components/shell/SessionGate";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <SessionGate>
      <AppShell>{children}</AppShell>
    </SessionGate>
  );
}
