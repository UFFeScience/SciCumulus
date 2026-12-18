import { NavLink, Outlet } from "react-router";
import { paths, useGet, type Info } from "../api";

const LINKS: [string, string, boolean][] = [
  ["/", "Workflows", true],
  ["/editor", "Editor", false],
  ["/executions", "Executions", false],
  ["/compare", "Compare", false],
  ["/provenance", "Provenance", false],
];

export function Layout() {
  const info = useGet<Info>(paths.info, { staleTime: 60_000 });
  return (
    <>
      <header className="top">
        <a className="brand" href="/">
          <svg width="18" height="18" viewBox="0 0 16 16" aria-hidden="true">
            <rect width="16" height="16" rx="3" fill="#1A2B45" />
            <path d="M3 11h3V5h4v6h3" stroke="#7FA6F5" strokeWidth="1.6" fill="none" />
          </svg>
          SciCumulus
        </a>
        <nav className="nav" aria-label="Main">
          {LINKS.map(([to, label, end]) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => (isActive ? "active" : "")}>
              {label}
            </NavLink>
          ))}
        </nav>
        {info.data && (
          <div className="topinfo">
            <span>Provenance: {info.data.database}</span>
            {!info.data.runs_allowed && <span>Read-only</span>}
            <span>v{info.data.version}</span>
          </div>
        )}
      </header>
      <main className="wrap">
        <Outlet />
      </main>
    </>
  );
}
