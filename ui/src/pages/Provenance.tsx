import { sql as sqlLanguage } from "@codemirror/lang-sql";
import * as Plot from "@observablehq/plot";
import { useMutation } from "@tanstack/react-query";
import CodeMirror from "@uiw/react-codemirror";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { paths, post, useGet, type ExecutionDetail, type ExecutionSummary, type Info, type QueryOut, type TableOut, type WorkflowSummary } from "../api";
import { PlotChart } from "../components/Plot";
import { Card, Empty, Loading, Problem, useView } from "../components/ui";
import { cell, csv } from "../format";
import { Lineage } from "./Relations";

type Saved = { title: string; note: string; sql: (e: number, dialect: string, finalOutput: string | null) => string | null };

const seconds = (dialect: string, end: string, start: string) =>
  dialect === "postgresql" ? `extract(epoch FROM ${end} - ${start})` : `(julianday(${end}) - julianday(${start})) * 86400`;

export const SAVED: Saved[] = [
  {
    title: "Time per activity and machine",
    note: "PostgreSQL and SQLite",
    sql: (e, d) => `SELECT ea.tag AS activity, m.hostname AS machine, count(*) AS activations,
       round(avg(${seconds(d, "a.endtime", "a.starttime")}), 3) AS avg_s,
       sum(CASE WHEN a.status = 'FINISHED_WITH_ERROR' THEN 1 ELSE 0 END) AS errors
FROM public.eactivation a
JOIN public.eactivity ea ON ea.actid = a.actid
LEFT JOIN public.emachine m ON m.machineid = a.machineid
WHERE ea.wkfid = ${e} AND a.endtime IS NOT NULL
GROUP BY ea.tag, m.hostname
ORDER BY 1, 2`,
  },
  {
    title: "Activations with errors",
    note: "PostgreSQL and SQLite",
    sql: (e) => `SELECT a.taskid, ea.tag AS activity, a.exitstatus, a.failure_tries, a.terr
FROM public.eactivation a
JOIN public.eactivity ea ON ea.actid = a.actid
WHERE ea.wkfid = ${e} AND a.status = 'FINISHED_WITH_ERROR'
ORDER BY a.taskid`,
  },
  {
    title: "Retried activations",
    note: "uses eactivation_attempt",
    sql: (e) => `SELECT t.taskid, ea.tag AS activity, count(*) AS attempts,
       sum(CASE WHEN t.outcome = 'failed' THEN 1 ELSE 0 END) AS failed,
       sum(CASE WHEN t.outcome = 'lost' THEN 1 ELSE 0 END) AS lost
FROM public.eactivation_attempt t
JOIN public.eactivation a ON a.taskid = t.taskid
JOIN public.eactivity ea ON ea.actid = a.actid
WHERE ea.wkfid = ${e}
GROUP BY t.taskid, ea.tag
HAVING count(*) > 1
ORDER BY attempts DESC, t.taskid`,
  },
  {
    title: "Files written by an activity",
    note: "PostgreSQL and SQLite",
    sql: (e) => `SELECT ea.tag AS activity, f.taskid, f.fdir, f.fname, f.fsize, f.fieldname
FROM public.efile f
JOIN public.eactivity ea ON ea.actid = f.actid
WHERE ea.wkfid = ${e}
ORDER BY f.taskid, f.fname`,
  },
  {
    title: "The final output relation",
    note: "PostgreSQL and SQLite",
    sql: (e, _d, out) => (out ? `SELECT * FROM ${out.toLowerCase()} WHERE ewkfid = ${e} ORDER BY ok` : null),
  },
  {
    title: "Slow attempts (mean + 2.33 sd)",
    note: "PostgreSQL only",
    sql: (e, d) =>
      d !== "postgresql"
        ? null
        : `WITH t AS (
  SELECT ea.tag AS activity, x.taskid, x.attempt, extract(epoch FROM x.endtime - x.starttime) AS s
  FROM public.eactivation_attempt x
  JOIN public.eactivation a ON a.taskid = x.taskid
  JOIN public.eactivity ea ON ea.actid = a.actid
  WHERE ea.wkfid = ${e} AND x.outcome = 'succeeded'
), limits AS (
  SELECT activity, avg(s) + 2.33 * stddev_samp(s) AS threshold FROM t GROUP BY activity
)
SELECT t.activity, t.taskid, t.attempt, round(t.s::numeric, 3) AS seconds, round(l.threshold::numeric, 3) AS threshold
FROM t JOIN limits l ON l.activity = t.activity
WHERE t.s > l.threshold
ORDER BY t.s DESC`,
  },
];

export function ProvenancePage() {
  const [params, setParams] = useSearchParams();
  const info = useGet<Info>(paths.info);
  const workflows = useGet<WorkflowSummary[]>(paths.workflows);
  const usable = (workflows.data ?? []).filter((w) => !w.error && w.executions > 0);
  const wid = params.get("w") ?? usable[0]?.id ?? null;
  const executions = useGet<ExecutionSummary[]>(wid ? paths.executions(wid) : null);
  const eid = Number(params.get("e") ?? executions.data?.[0]?.id ?? 0);
  const detail = useGet<ExecutionDetail>(wid && eid ? paths.execution(wid, eid) : null);
  const tables = useGet<TableOut[]>(wid ? paths.tables(wid) : null);
  const [sql, setSql] = useState(params.get("sql") ?? "");
  const dialect = info.data?.dialect ?? "sqlite";
  const outputs = (detail.data?.relations ?? []).filter((r) => r.kind === "Output");
  const finalOutput = outputs.at(-1)?.name ?? null;

  useEffect(() => {
    if (!sql && eid) setSql(SAVED[0].sql(eid, dialect, finalOutput) ?? "");
  }, [eid, dialect, finalOutput, sql]);

  const run = useMutation({ mutationFn: (text: string) => post<QueryOut>(paths.sql(wid!), { sql: text }) });

  if (workflows.isLoading) return <Loading />;
  if (!usable.length) return <Empty>No workflow has provenance yet: run one first.</Empty>;

  return (
    <>
      <div className="xh">
        <h1 style={{ fontSize: 20 }}>Provenance</h1>
        <div className="sub">Ask the provenance database directly. Tables, columns and status values follow the original schema, so existing queries keep working.</div>
      </div>
      <Card>
        <div className="form">
          <label className="field">
            <span className="fl">Workflow</span>
            <select className="in" value={wid ?? ""} onChange={(e) => setParams({ w: e.target.value })}>
              {usable.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.tag}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="fl">Execution</span>
            <select className="in" value={eid} onChange={(e) => setParams({ w: wid!, e: e.target.value })}>
              {(executions.data ?? []).map((x) => (
                <option key={x.id} value={x.id}>
                  {x.tag} (ewkfid {x.id}, {x.state.replace(/_/g, " ")})
                </option>
              ))}
            </select>
            <span className="hint">The saved queries filter on its ewkfid.</span>
          </label>
        </div>
      </Card>
      <div className="split">
        <div style={{ display: "flex", flexDirection: "column", gap: 12, minWidth: 0 }}>
          <Card title="SQL" sub={`Read-only, ${dialect === "postgresql" ? "PostgreSQL" : "SQLite"}, 10 s time limit, at most 10,000 rows. Unqualified names are this workflow's relations; the catalog is in public.`}>
            <CodeMirror value={sql} onChange={setSql} extensions={[sqlLanguage()]} basicSetup={{ lineNumbers: true, foldGutter: false }} minHeight="140px" aria-label="SQL" />
            <div className="toolbar">
              <button type="button" className="btn primary" onClick={() => run.mutate(sql)} disabled={!sql.trim() || run.isPending}>
                Run query
              </button>
              {run.data && (
                <>
                  <span className="sub">
                    {run.data.rows.length} row{run.data.rows.length === 1 ? "" : "s"}
                    {run.data.truncated ? " (cut at 10,000)" : ""} in {(run.data.seconds * 1000).toFixed(0)} ms
                  </span>
                  <button
                    type="button"
                    className="btn small"
                    onClick={() => {
                      const blob = new Blob([csv(run.data!.columns, run.data!.rows)], { type: "text/csv" });
                      const link = document.createElement("a");
                      link.href = URL.createObjectURL(blob);
                      link.download = "query.csv";
                      link.click();
                      URL.revokeObjectURL(link.href);
                    }}
                  >
                    Download CSV
                  </button>
                </>
              )}
            </div>
            <Problem error={run.error} />
          </Card>
          {run.data && <Result result={run.data} />}
          <LineageForm wid={wid!} eid={eid} detail={detail.data} />
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <Card title="Saved queries">
            {SAVED.map((q) => {
              const text = eid ? q.sql(eid, dialect, finalOutput) : null;
              return (
                <button key={q.title} type="button" className="btn" style={{ justifyContent: "space-between" }} disabled={!text} onClick={() => text && setSql(text)}>
                  {q.title}
                  <span className="sub">{q.note}</span>
                </button>
              );
            })}
          </Card>
          <Card title="Tables" sub="rows; click to look at one">
            <Problem error={tables.error} />
            <div className="tw">
              <table className="t">
                <tbody>
                  {(tables.data ?? []).map((t) => (
                    <tr key={`${t.schema_name}.${t.name}`} className="click" onClick={() => setSql(`SELECT * FROM ${quoteName(t.schema_name)}.${t.name} LIMIT 100`)}>
                      <td className="mono">
                        {t.schema_name === "public" ? "" : `${t.schema_name}.`}
                        {t.name} {t.added && <span className="pill p-info">new</span>}
                      </td>
                      <td className="r">{t.rows.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="sub">Marked new: tables the original schema did not have (see docs/MIGRATION.md).</div>
          </Card>
        </div>
      </div>
    </>
  );
}

function quoteName(name: string) {
  return /^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${name.replace(/"/g, '""')}"`;
}

function Result({ result }: { result: QueryOut }) {
  const [view, control] = useView("table");
  const numeric = result.columns.findIndex((_, i) => result.rows.length > 0 && result.rows.every((r) => typeof r[i] === "number" || r[i] === null));
  const labelColumn = result.columns.findIndex((_, i) => i !== numeric);
  const chartable = numeric >= 0 && result.rows.length > 0 && result.rows.length <= 500;
  const data = result.rows.map((r, i) => ({ label: labelColumn >= 0 ? cell(r[labelColumn]) : String(i + 1), value: r[numeric] as number }));
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: Math.min(40 + 20 * data.length, 700),
      marginLeft: 120,
      x: { label: result.columns[numeric], grid: true },
      y: { label: null, domain: data.map((d) => d.label) },
      marks: [Plot.barX(data, { x: "value", y: "label", fill: "#257de0", insetTop: 2, insetBottom: 2 }), Plot.ruleX([0]), Plot.tip(data, Plot.pointerY({ x: "value", y: "label" }))],
    }),
    [data, numeric, result.columns],
  );
  return (
    <Card title="Result" actions={chartable ? control : undefined}>
      {result.rows.length === 0 ? (
        <Empty>No rows.</Empty>
      ) : view === "chart" && chartable ? (
        <>
          <div className="sub">
            {result.columns[numeric]} by {labelColumn >= 0 ? result.columns[labelColumn] : "row"}
          </div>
          <PlotChart make={make} label={`${result.columns[numeric]} per row`} />
        </>
      ) : (
        <div className="tw" style={{ maxHeight: 520 }}>
          <table className="t">
            <thead>
              <tr>
                {result.columns.map((c, i) => (
                  <th key={i}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((r, i) => (
                <tr key={i}>
                  {r.map((v, j) => (
                    <td key={j} className={typeof v === "number" ? "r" : ""}>
                      {cell(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function LineageForm({ wid, eid, detail }: { wid: string; eid: number; detail?: ExecutionDetail }) {
  const outputs = (detail?.relations ?? []).filter((r) => r.kind === "Output");
  const [relation, setRelation] = useState("");
  const [key, setKey] = useState("");
  const [shown, setShown] = useState<{ relation: string; key: number } | null>(null);
  const chosen = relation || outputs.at(-1)?.name || "";
  return (
    <>
      <Card title="Lineage" sub="From an output tuple back to the input files: give its relation and its ok (the key column of an output relation).">
        <form
          className="toolbar"
          onSubmit={(e) => {
            e.preventDefault();
            if (chosen && key) setShown({ relation: chosen, key: Number(key) });
          }}
        >
          <select className="in" aria-label="Relation" value={chosen} onChange={(e) => setRelation(e.target.value)}>
            {outputs.map((r) => (
              <option key={r.name} value={r.name}>
                {r.name}
              </option>
            ))}
          </select>
          <input className="in" type="number" aria-label="ok" placeholder="ok" value={key} onChange={(e) => setKey(e.target.value)} style={{ width: 110 }} />
          <button type="submit" className="btn" disabled={!key}>
            Trace
          </button>
        </form>
      </Card>
      {shown && <Lineage key={`${shown.relation}/${shown.key}`} wid={wid} eid={eid} name={shown.relation} tupleKey={shown.key} onClose={() => setShown(null)} />}
    </>
  );
}
