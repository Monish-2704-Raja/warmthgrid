import Link from "next/link";

export function Mark({ className = "size-5" }: { className?: string }) {
  // a grid of four cells, one lit: the warm cell in the grid
  return (
    <svg aria-hidden viewBox="0 0 20 20" className={className}>
      <rect x="1" y="1" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="11" y="1" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="1" y="11" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="11" y="11" width="8" height="8" rx="1.5" className="fill-emerald" />
    </svg>
  );
}

export function Brand({ href = "/" }: { href?: string | null }) {
  const inner = (
    <>
      <Mark />
      <span className="text-[15px] font-semibold tracking-tight text-fg">WarmthGrid</span>
    </>
  );
  return href ? <Link href={href} className="flex items-center gap-2 rounded-md">{inner}</Link> : <span className="flex items-center gap-2">{inner}</span>;
}
