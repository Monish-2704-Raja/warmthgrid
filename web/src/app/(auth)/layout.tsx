import { Brand } from "@/components/shell/Brand";
import { ThemeToggle } from "@/components/shell/ThemeToggle";

/** Sign-in and account setup: a single focused column, no navigation. */
export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col bg-ink">
      <header className="flex h-14 items-center justify-between px-5 sm:px-8">
        <Brand href={null} />
        <ThemeToggle />
      </header>
      <main id="main" className="flex flex-1 items-start justify-center px-5 pb-16 pt-[8vh] sm:pt-[12vh]">
        <div className="w-full max-w-[400px]">{children}</div>
      </main>
      <footer className="px-5 pb-6 text-center text-2xs text-fg-faint sm:px-8">
        Access is limited to authorised relief staff. Sign-ins are recorded.
      </footer>
    </div>
  );
}
