import * as Plot from "@observablehq/plot";
import { useCallback } from "react";
import { Link, useSearchParams } from "react-router";
import { paths, useGet, type Comparison, type ExecutionSummary, type WorkflowSummary } from "../api";
import { PlotChart } from "../components/Plot";
import { Card, Empty, Loading, Problem, StatePill, Tile, useView } from "../components/ui";
import { cell, seconds } from "../format";

const A = "#257de0";
const B = "#f47230";

export function ComparePage() {
  const [params, setParams] = useSearchParams();
  const workflows = useGet<WorkflowSummary[]>(paths.workflows);
  const usable = (workflows.data ?? []).filter((w) => !w.error && w.executions > 0);
  const wid = params.get("w") ?? usable[0]?.id ?? null;
  const executions = useGet<ExecutionSummary[]>(wid ? paths.executions(wid) : null);
  const list = executions.data ?? [];
  const b = Number(params.get("b") ?? list[0]?.id ?? 0);
  const a = Number(params.get("a") ?? list.find((x) => x.id !== b)?.id ?? 0);
  const result = useGet<Comparison>(wid && a && b ? paths.compare(wid, a, b) : null);
  const set = (next: Record<string, string>) => setParams({ ...Object.fromEntries(params), ...next });
  const label = (x: ExecutionSummary) => `${x.tag}: ${x.state.replace(/_/g, " ")}${x.elapsed !== null ? `, ${seconds(x.elapsed)}` : ""}${x.failed ? `, ${x.failed} errors` : ""}`;

  return (
    <>
      <div className="xh">
        <h1 style={{ fontSize: 20 }}>Compare executions</h1>
        <div className="sub">Two executions of the same workflow. Output tuples are matched on the lines of the input files they come from.</div>
      </div>
      <Card>
        <Problem error={workflows.error ?? executions.error} />
        <div className="form" style={{ gridTemplateColumns: "minmax(160px, 1fr) minmax(220px, 2fr) auto minmax(220px, 2fr)" }}>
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
            <span className="fl">
              <span className="sw" style={{ background: A }} /> A
            </span>
            <select className="in" value={a} onChange={(e) => set({ a: e.target.value })}>
              {list.map((x) => (
                <option key={x.id} value={x.id}>
                  {label(x)}
                </option>
              ))}
            </select>
          </label>
          <div className="field">
            <span className="fl">&nbsp;</span>
            <button type="button" className="btn" onClick={() => set({ a: String(b), b: String(a) })}>
              Swap
            </button>
          </div>
          <label className="field">
            <span className="fl">
              <span className="sw" style={{ background: B }} /> B
            </span>
            <select className="in" value={b} onChange={(e) => set({ b: e.target.value })}>
              {list.map((x) => (
                <option key={x.id} value={x.id}>
                  {label(x)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {list.length < 2 && !executions.isLoading && <div className="note">This workflow has {list.length} execution{list.length === 1 ? "" : "s"}: run it again under another tag to compare.</div>}
      </Card>
      <Problem error={result.error} />
      {result.isLoading && <Loading what="Comparing" />}
      {result.data && <Result c={result.data} wid={wid!} />}
    </>
  );
}

function change(a: number | null, b: number | null) {
  if (a === null || b === null || a === 0) return "";
  const p = Math.round((100 * (b - a)) / a);
  return p === 0 ? "about the same" : p < 0 ? `B took ${-p}% less time` : `B took ${p}% more time`;
}

function Result({ c, wid }: { c: Comparison; wid: string }) {
  const slots = c.settings.find((s) => s.name === "Worker slots used");
  return (
    <>
      <div className="tiles">
        <Tile label="Whole run" value={`${seconds(c.a.elapsed)} → ${seconds(c.b.elapsed)}`} sub={change(c.a.elapsed, c.b.elapsed)} />
        <Tile label="Slots" value={`${slots?.a ?? "–"} → ${slots?.b ?? "–"}`} sub={`${c.a.workers.join(", ")} → ${c.b.workers.join(", ")}`} />
        <Tile label="Activations finished" value={`${c.a.finished} → ${c.b.finished}`} sub={`of ${c.a.activations} and ${c.b.activations}`} />
        <Tile label="With error" value={`${c.a.failed} → ${c.b.failed}`} sub=" " />
        <Tile label="Attempts" value={`${c.a.attempts} → ${c.b.attempts}`} sub=" " />
        {c.relation && <Tile label="Output tuples" value={`${c.same + c.only_a + c.differ} → ${c.same + c.only_b + c.differ}`} sub={`relation ${c.relation}`} />}
      </div>
      <div className="row">
        <Phases c={c} />
        <Durations c={c} />
      </div>
      {c.relation && <Outputs c={c} wid={wid} />}
      {c.input_relation && (
        <Card title={`Input differences, ${c.input_relation}`} sub={c.input_differences.length ? `${c.input_differences.length} line(s) differ` : "The same input in both."}>
          {c.input_differences.length > 0 && (
            <div className="tw">
              <table className="t">
                <thead>
                  <tr>
                    <th>Line</th>
                    {c.input_columns.map((col) => (
                      <th key={col} className="r">
                        {col} in A
                      </th>
                    ))}
                    {c.input_columns.map((col) => (
                      <th key={`b${col}`} className="r">
                        {col} in B
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {c.input_differences.map((d) => (
                    <tr key={d.line}>
                      <td>{d.line}</td>
                      {c.input_columns.map((_, i) => (
                        <td key={i} className="r">
                          {d.a ? cell(d.a[i]) : "–"}
                        </td>
                      ))}
                      {c.input_columns.map((_, i) => (
                        <td key={`b${i}`} className="r" style={{ fontWeight: d.a && d.b && d.a[i] !== d.b[i] ? 700 : undefined }}>
                          {d.b ? cell(d.b[i]) : "–"}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
      <Card title="Settings" sub="As each execution recorded them.">
        <div className="tw">
          <table className="t">
            <thead>
              <tr>
                <th>Setting</th>
                <th>A</th>
                <th>B</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {c.settings.map((s) => (
                <tr key={s.name}>
                  <th>{s.name}</th>
                  <td className="mono">{s.a ?? "–"}</td>
                  <td className="mono">{s.b ?? "–"}</td>
                  <td>{s.a !== s.b && <span className="pill p-info">differs</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

function Phases({ c }: { c: Comparison }) {
  const [view, control] = useView();
  const rows = c.phases.flatMap((p) => [
    { activity: p.activity, run: "A", start: p.a_start, end: p.a_end },
    { activity: p.activity, run: "B", start: p.b_start, end: p.b_end },
  ]).filter((r) => r.start !== null && r.end !== null);
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: 40 + 44 * c.phases.length,
      marginLeft: 90,
      x: { label: "seconds since the execution started", grid: true },
      y: { label: null, domain: ["A", "B"], axis: null },
      fy: { label: null, domain: c.phases.map((p) => p.activity) },
      color: { domain: ["A", "B"], range: [A, B] },
      marks: [
        Plot.barX(rows, { x1: "start", x2: "end", y: "run", fy: "activity", fill: "run", insetTop: 1, insetBottom: 1, rx: 2 }),
        Plot.tip(rows, Plot.pointer({ x1: "start", x2: "end", y: "run", fy: "activity", title: (d) => `${d.run}, ${d.activity}: ${seconds(d.start)} → ${seconds(d.end)}` })),
      ],
    }),
    [rows, c.phases],
  );
  return (
    <Card title="Time per phase" sub="When each activity's attempts ran, from the first start to the last end." actions={control}>
      <Legend />
      {rows.length === 0 ? (
        <Empty>No attempts.</Empty>
      ) : view === "chart" ? (
        <PlotChart make={make} label="Time per activity in A and B" />
      ) : (
        <table className="t">
          <thead>
            <tr>
              <th>Activity</th>
              <th className="r">A start</th>
              <th className="r">A end</th>
              <th className="r">B start</th>
              <th className="r">B end</th>
            </tr>
          </thead>
          <tbody>
            {c.phases.map((p) => (
              <tr key={p.activity}>
                <th>{p.activity}</th>
                <td className="r">{seconds(p.a_start)}</td>
                <td className="r">{seconds(p.a_end)}</td>
                <td className="r">{seconds(p.b_start)}</td>
                <td className="r">{seconds(p.b_end)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function Legend() {
  return (
    <div className="keys">
      <span className="key">
        <span className="sw" style={{ background: A }} />A
      </span>
      <span className="key">
        <span className="sw" style={{ background: B }} />B
      </span>
    </div>
  );
}

function Durations({ c }: { c: Comparison }) {
  const [view, control] = useView();
  const rows = c.durations.flatMap((d) => [
    { activity: d.activity, run: "A", median: d.a_median, p10: d.a_p10, p90: d.a_p90 },
    { activity: d.activity, run: "B", median: d.b_median, p10: d.b_p10, p90: d.b_p90 },
  ]).filter((r) => r.median !== null);
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: 40 + 44 * c.durations.length,
      marginLeft: 90,
      x: { label: "seconds per finished attempt", grid: true },
      y: { label: null, domain: ["A", "B"], axis: null },
      fy: { label: null, domain: c.durations.map((d) => d.activity) },
      color: { domain: ["A", "B"], range: [A, B] },
      marks: [
        Plot.ruleY(rows, { y: "run", fy: "activity", x1: "p10", x2: "p90", stroke: "run", strokeWidth: 2 }),
        Plot.dot(rows, { x: "median", y: "run", fy: "activity", fill: "run", r: 5, stroke: "white", strokeWidth: 2 }),
        Plot.tip(rows, Plot.pointer({ x: "median", y: "run", fy: "activity", title: (d) => `${d.run}, ${d.activity}: median ${seconds(d.median)}, 10th to 90th pct ${seconds(d.p10)} to ${seconds(d.p90)}` })),
      ],
    }),
    [rows, c.durations],
  );
  return (
    <Card title="Activation time" sub="Dot: median. Line: 10th to 90th percentile." actions={control}>
      <Legend />
      {rows.length === 0 ? (
        <Empty>No finished attempts.</Empty>
      ) : view === "chart" ? (
        <PlotChart make={make} label="Activation time per activity in A and B" />
      ) : (
        <table className="t">
          <thead>
            <tr>
              <th>Activity</th>
              <th className="r">Median A</th>
              <th className="r">Median B</th>
              <th className="r">90th pct A</th>
              <th className="r">90th pct B</th>
            </tr>
          </thead>
          <tbody>
            {c.durations.map((d) => (
              <tr key={d.activity}>
                <th>{d.activity}</th>
                <td className="r">{seconds(d.a_median)}</td>
                <td className="r">{seconds(d.b_median)}</td>
                <td className="r">{seconds(d.a_p90)}</td>
                <td className="r">{seconds(d.b_p90)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function Outputs({ c, wid }: { c: Comparison; wid: string }) {
  const base = (id: number) => `/w/${encodeURIComponent(wid)}/e/${id}`;
  return (
    <Card title={`Output differences, ${c.relation}`} sub="Tuples matched on the input lines they come from.">
      <div className="tiles">
        <Tile label="Same in both" value={c.same} />
        <Tile label="Only in A" value={c.only_a} />
        <Tile label="Only in B" value={c.only_b} />
        <Tile label="Values differ" value={c.differ} />
      </div>
      {c.differences.length > 0 && (
        <div className="tw">
          <table className="t">
            <thead>
              <tr>
                <th>Input line</th>
                {c.columns.map((col) => (
                  <th key={col} className="r">
                    {col} in A
                  </th>
                ))}
                {c.columns.map((col) => (
                  <th key={`b${col}`} className="r">
                    {col} in B
                  </th>
                ))}
                <th>Why</th>
              </tr>
            </thead>
            <tbody>
              {c.differences.map((d) => (
                <tr key={d.line}>
                  <td>{d.line}</td>
                  {c.columns.map((_, i) => (
                    <td key={i} className="r">
                      {d.a ? cell(d.a[i]) : <span className="sub">no tuple</span>}
                    </td>
                  ))}
                  {c.columns.map((_, i) => (
                    <td key={`b${i}`} className="r">
                      {d.b ? cell(d.b[i]) : <span className="sub">no tuple</span>}
                    </td>
                  ))}
                  <td className="wrap-text">
                    <WhyLink why={d.why} a={base(c.a.id)} b={base(c.b.id)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="toolbar sub">
        <StatePill state={c.a.state} /> A is {c.a.tag}; <StatePill state={c.b.state} /> B is {c.b.tag}.
      </div>
    </Card>
  );
}

/** "act1 #17 ended with an error in B" links #17 to that activation. */
function WhyLink({ why, a, b }: { why: string; a: string; b: string }) {
  const m = why.match(/^(.*)#(\d+)(.*) in ([AB])$/);
  if (!m) return <>{why}</>;
  return (
    <>
      {m[1]}
      <Link to={`${m[4] === "A" ? a : b}/a/${m[2]}`}>#{m[2]}</Link>
      {m[3]} in {m[4]}
    </>
  );
}
