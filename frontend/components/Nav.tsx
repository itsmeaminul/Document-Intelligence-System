"use client";
import Link from "next/link";
import Logo from "./Logo";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

type Theme = "system" | "light" | "dark";
function applyTheme(t: Theme) {
  const el = document.documentElement;
  if (t === "system") { el.removeAttribute("data-theme"); localStorage.removeItem("theme"); }
  else { el.setAttribute("data-theme", t); localStorage.setItem("theme", t); }
}

function ThemeToggle() {
  const [t, setT] = useState<Theme>("system");
  useEffect(() => { const v = localStorage.getItem("theme"); if (v === "light" || v === "dark") setT(v); }, []);
  const set = (v: Theme) => { setT(v); applyTheme(v); };
  const opt = (v: Theme, icon: string, label: string) => (
    <button className={t === v ? "on" : ""} onClick={() => set(v)} title={label} aria-label={label} aria-pressed={t === v}>{icon}</button>
  );
  return <div className="themebtn" role="group" aria-label="Theme">{opt("light", "☀", "Light theme")}{opt("system", "◐", "Match system")}{opt("dark", "☾", "Dark theme")}</div>;
}

export default function Nav() {
  const path = usePathname();
  const item = (href: string, label: string, active: boolean) => (
    <Link href={href} className={active ? "active" : ""}>{label}</Link>
  );
  return (
    <header className="nav">
      <div className="nav-in">
        <Link href="/" className="brand">
          <Logo size={32} /> Document Intelligence
        </Link>
        <nav>
          {item("/", "Documents", path === "/" || path.startsWith("/documents"))}
          {item("/search", "Search", path.startsWith("/search"))}
          {item("/compare", "Cross-verify", path.startsWith("/compare"))}
          {item("/settings", "Settings", path.startsWith("/settings"))}
        </nav>
        <ThemeToggle />
      </div>
    </header>
  );
}
