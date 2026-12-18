import { useState, type ReactNode } from "react";
import { ApiError } from "../api";
import { activityColors, FAILED } from "../colors";

export function Card({ title, sub, actions, children }: { title?: ReactNode; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <div className="ch">
          <div>
            {title && <h2>{title}</h2>}
            {sub && <div className="sub">{sub}</div>}
          </div>
          {actions && <div className="toolbar">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export function Tile({ label, value, sub, icon }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="tile">
      <div className="l">
        {icon}
        {label}
      </div>
      <div className="v">{value}</div>
      {sub !== undefined && <div className="s">{sub}</div>}
    </div>
  );
}

const STATES: Record<string, [string, string, boolean?]> = {
  finished: ["p-ok", "Finished"],
  finished_with_errors: ["p-err", "Finished with errors"],
  running: ["p-info", "Running", true],
  unfinished: ["p-warn", "Unfinished"],
  not_started: ["p-ready", "Not started"],
  FINISHED: ["p-ok", "Finished"],
  FINISHED_WITH_ERROR: ["p-err", "Finished with error"],
  RUNNING: ["p-info", "Running", true],
  READY: ["p-ready", "Ready"],
  BLOCKED: ["p-ready", "Blocked"],
  PIPELINED: ["p-ready", "Pipelined"],
  ABORT: ["p-err", "Aborted"],
  succeeded: ["p-ok", "Succeeded"],
  failed: ["p-err", "Failed"],
  lost: ["p-warn", "Lost"],
  interrupted: ["p-warn", "Interrupted"],
  duplicate: ["p-ready", "Duplicate"],
};

/** A state as a pill: always with a label, failures also with ×. */
export function StatePill({ state }: { state: string | null | undefined }) {
  const [cls, label, live] = STATES[state ?? ""] ?? ["p-ready", state ?? "–"];
  return (
    <span className={`pill ${cls}`} title={state ?? undefined}>
      {cls === "p-err" ? <span aria-hidden="true">×</span> : <span className={`dot${live ? " live" : ""}`} />}
      {label}
    </span>
  );
}

export function Seg<T extends string>({ value, options, onChange, label }: { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map(([v, text]) => (
        <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}>
          {text}
        </button>
      ))}
    </div>
  );
}

/** A Chart / Table switch for a card. */
export function useView(initial: "chart" | "table" = "chart") {
  const [view, setView] = useState<"chart" | "table">(initial);
  const control = <Seg label="Show as" value={view} options={[["chart", "Chart"], ["table", "Table"]]} onChange={setView} />;
  return [view, control] as const;
}

export function Keys({ tags, failed = false, extra }: { tags: string[]; failed?: boolean; extra?: ReactNode }) {
  const colors = activityColors(tags);
  return (
    <div className="keys">
      {tags.map((t) => (
        <span key={t} className="key">
          <span className="sw" style={{ background: colors.get(t) }} />
          {t}
        </span>
      ))}
      {failed && (
        <span className="key">
          <span className="sw" style={{ background: FAILED }} />× failed attempt
        </span>
      )}
      {extra}
    </div>
  );
}

export function Problem({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof ApiError || error instanceof Error ? error.message : String(error);
  return <div className="note err" role="alert">{message}</div>;
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="loading">{what}…</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Code({ children, light = false }: { children: ReactNode; light?: boolean }) {
  return <pre className={`code${light ? " light" : ""}`}>{children}</pre>;
}
