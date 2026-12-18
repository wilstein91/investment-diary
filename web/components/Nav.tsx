"use client";
// 상단 내비. 달력 <-> 쓴 날 목록을 오갈 때 보던 달(?month=)을 이어 줍니다.
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";

export default function Nav() {
  const path = usePathname();
  const month = useSearchParams().get("month");
  const q = month ? `?month=${month}` : "";
  const links = [
    { href: "/", label: "오늘", active: path === "/" || path.startsWith("/write") },
    { href: `/calendar${q}`, label: "달력", active: path.startsWith("/calendar") },
    { href: `/list${q}`, label: "쓴 날 목록", active: path.startsWith("/list") },
  ];
  return (
    <header className="border-b border-line bg-card">
      <div className="mx-auto flex h-14 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
        <Link href="/" className="font-serif text-lg font-bold tracking-tight text-accent">
          투자일기
        </Link>
        <nav aria-label="주 메뉴" className="flex gap-1">
          {links.map((l) => (
            <Link
              key={l.label}
              href={l.href}
              aria-current={l.active ? "page" : undefined}
              className={`rounded-md px-3 py-1.5 text-sm ${
                l.active ? "bg-accent text-white" : "text-ink hover:bg-accent-soft"
              }`}
            >
              {l.label}
            </Link>
          ))}
        </nav>
      </div>
    </header>
  );
}
