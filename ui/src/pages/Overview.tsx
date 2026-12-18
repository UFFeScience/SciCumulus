import * as Plot from "@observablehq/plot";
import { useCallback, useMemo } from "react";
import { Link } from "react-router";
import type { Attempt } from "../api";
import { activityColors, FAILED } from "../colors";
import { PlotChart } from "../components/Plot";
import { Card, Empty, Keys, StatePill, Tile, useView } from "../components/ui";
import { count, percent, percentile, seconds } from "../format";
import { useExecution } from "./Execution";

export const t0 = (attempts: Attempt[], started: string | null) =>
  started ? new Date(started).getTime() : Math.min(...attempts.map((a) => (a.started ? new Date(a.started).getTime() : Infinity)));

export function durationOf(a: Attempt, now = Date.now()): number | null {
  if (!a.started) return null;
  return ((a.ended ? new Date(a.ended).getTime() : now) - new Date(a.started).getTime()) / 1000;
}

export function Overview() {
  const { wid, eid, detail, attempts, tags } = useExecution();
  const s = detail.summary;
  const retries = attempts.filter((a) => a.attempt > 1).length;
  const lost = attempts.filter((a) => a.outcome === "lost").length;
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;

  return (
    <>
      <div className="tiles">
        <Tile label={s.state === "running" ? "Elapsed" : "Took"} value={seconds(s.elapsed)} sub={s.workers.length ? `on ${s.workers.join(", ")}` : "no worker yet"} />
        <Tile label="Activations" value={s.activations} sub={detail.activities.map((a) => `${a.tag} ${a.activations}`).join(", ")} />
        <Tile label="Finished" value={s.finished} sub={`${percent(s.finished, s.activations)} of all`} />
        <Tile label="Running" value={s.running} sub={lost ? `${count(lost, "attempt")} lost and handed out again` : " "} />
        <Tile label="Ready" value={s.ready} sub={s.ready ? "waiting for a slot" : "none waiting"} />
        <Tile
          label="With error"
          value={s.failed ? <span style={{ color: FAILED }}>× {s.failed}</span> : 0}
          sub={s.failed ? `reached max_failure (${detail.max_failure})` : "none"}
        />
        <Tile label="Attempts" value={s.attempts} sub={retries ? `${retries} were retries` : "no retries"} />
      </div>
      <ActivityFlow />
      <div className="row">
        <FinishedOverTime />
        <ActivationTimes />
      </div>
      <div className="row">
        <WorkerLoad />
        <Failures base={base} />
      </div>
      {tags.length > 8 && <div className="note">More than eight activities: the ninth and later share a gray color; their names label every mark.</div>}
    </>
  );
}

function ActivityFlow() {
  const { wid, eid, detail, tags } = useExecution();
  const colors = activityColors(tags);
  const relations = new Map(detail.relations.map((r) => [r.name, r]));
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}/relations`;
  return (
    <Card title="Activities" sub="In workflow order; each box counts its activations, the bar shows how far it got.">
      <div className="flow">
        {detail.activities.map((a, i) => {
          const input = relations.get(a.inputs[0]);
          const output = relations.get(a.outputs[0]);
          const total = Math.max(a.activations, 1);
          return (
            <div key={a.tag} style={{ display: "contents" }}>
              {(i === 0 || !input?.dependency) && input && (
                <>
                  <div className="node relation">
                    <Link to={`${base}/${encodeURIComponent(input.name)}`} className="mono">
                      {input.name}
                    </Link>
                    <span className="sub">input, {count(input.tuples, "tuple")}</span>
                  </div>
                  <div className="arrow">→</div>
                </>
              )}
              <div className="node">
                <h3>
                  <span className="sw" style={{ background: colors.get(a.tag) }} />
                  {a.tag}
                  <span className="pill p-ready mono">{a.operator}</span>
                  <StatePill state={a.status} />
                </h3>
                <div className="bar" role="img" aria-label={`${a.finished} finished, ${a.failed} with error, ${a.running} running of ${a.activations}`}>
                  <span style={{ width: `${(100 * a.finished) / total}%`, background: colors.get(a.tag) }} />
                  <span style={{ width: `${(100 * a.failed) / total}%`, background: FAILED }} />
                  <span style={{ width: `${(100 * a.running) / total}%`, background: "#9AA3B0" }} />
                </div>
                <span className="sub">
                  {a.finished} finished{a.failed ? `, × ${a.failed} with error` : ""}
                  {a.running ? `, ${a.running} running` : ""}
                  {a.ready ? `, ${a.ready} ready` : ""} · {count(a.activations, "activation")}
                  {a.median_seconds !== null ? `, median ${seconds(a.median_seconds)}` : ""}
                </span>
              </div>
              {output && (
                <>
                  <div className="arrow">→</div>
                  <div className="node relation">
                    <Link to={`${base}/${encodeURIComponent(output.name)}`} className="mono">
                      {output.name}
                    </Link>
                    <span className="sub">output, {count(output.tuples, "tuple")}</span>
                  </div>
                  {i < detail.activities.length - 1 && <div className="arrow">→</div>}
                </>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

function FinishedOverTime() {
  const { detail, attempts, tags } = useExecution();
  const [view, control] = useView();
  const colors = activityColors(tags);
  const start = t0(attempts, detail.summary.started);
  const points = useMemo(() => {
    const result: { activity: string; t: number; n: number }[] = [];
    for (const tag of tags) {
      const ends = attempts
        .filter((a) => a.activity === tag && a.outcome === "succeeded" && a.ended)
        .map((a) => (new Date(a.ended!).getTime() - start) / 1000)
        .sort((x, y) => x - y);
      result.push({ activity: tag, t: 0, n: 0 });
      ends.forEach((t, i) => result.push({ activity: tag, t, n: i + 1 }));
    }
    return result;
  }, [attempts, tags, start]);
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: 220,
      marginLeft: 40,
      x: { label: "seconds since start", grid: true },
      y: { label: "finished", grid: true },
      color: { domain: tags, range: tags.map((t) => colors.get(t)!) },
      marks: [
        Plot.ruleY([0]),
        Plot.line(points, { x: "t", y: "n", stroke: "activity", strokeWidth: 2, curve: "step-after" }),
        Plot.crosshairX(points, { x: "t", y: "n", color: "activity" }),
        Plot.tip(points, Plot.pointerX({ x: "t", y: "n", title: (d) => `${d.activity}: ${d.n} finished by ${seconds(d.t)}` })),
      ],
    }),
    [points, tags, colors],
  );
  const table = useMemo(() => {
    const last = Math.max(0, ...points.map((p) => p.t));
    const steps = 10;
    return Array.from({ length: steps + 1 }, (_, i) => {
      const t = (last * i) / steps;
      return { t, counts: tags.map((tag) => points.filter((p) => p.activity === tag && p.t <= t).reduce((m, p) => Math.max(m, p.n), 0)) };
    });
  }, [points, tags]);
  return (
    <Card title="Finished activations over time" actions={control}>
      <Keys tags={tags} />
      {view === "chart" ? (
        <PlotChart make={make} label="Finished activations over time, per activity" />
      ) : (
        <div className="tw">
          <table className="t">
            <thead>
              <tr>
                <th>Time</th>
                {tags.map((t) => (
                  <th key={t} className="r">
                    {t} finished
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.map((row) => (
                <tr key={row.t}>
                  <td>{seconds(row.t)}</td>
                  {row.counts.map((c, i) => (
                    <td key={tags[i]} className="r">
                      {c}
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

function ActivationTimes() {
  const { attempts, tags } = useExecution();
  const [view, control] = useView();
  const colors = activityColors(tags);
  const durations = useMemo(
    () =>
      attempts
        .filter((a) => a.outcome === "succeeded")
        .map((a) => ({ activity: a.activity, seconds: durationOf(a) ?? 0, taskid: a.taskid })),
    [attempts],
  );
  const stats = tags.map((tag) => {
    const values = durations.filter((d) => d.activity === tag).map((d) => d.seconds).sort((a, b) => a - b);
    return { tag, n: values.length, min: values[0] ?? null, median: percentile(values, 50), p90: percentile(values, 90), max: values.at(-1) ?? null };
  });
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: 60 + 40 * tags.length,
      marginLeft: 70,
      x: { label: "seconds per finished attempt", grid: true },
      y: { label: null, domain: tags },
      color: { domain: tags, range: tags.map((t) => colors.get(t)!) },
      marks: [
        Plot.tickX(durations, { x: "seconds", y: "activity", stroke: "activity", strokeOpacity: 0.55, strokeWidth: 1.5 }),
        Plot.dot(
          stats.filter((s) => s.median !== null),
          { x: "median", y: "tag", r: 5, fill: "white", stroke: "#15181D", strokeWidth: 2, title: (s) => `${s.tag}: median ${seconds(s.median)}` },
        ),
        Plot.tip(durations, Plot.pointer({ x: "seconds", y: "activity", title: (d) => `${d.activity} #${d.taskid}: ${seconds(d.seconds)}` })),
      ],
    }),
    [durations, stats, tags, colors],
  );
  return (
    <Card title="Activation time" sub="One tick per finished attempt; the ring is the median." actions={control}>
      {durations.length === 0 ? (
        <Empty>No attempt has finished yet.</Empty>
      ) : view === "chart" ? (
        <PlotChart make={make} label="Time of each finished attempt, per activity" />
      ) : (
        <div className="tw">
          <table className="t">
            <thead>
              <tr>
                <th>Activity</th>
                <th className="r">Finished</th>
                <th className="r">Min</th>
                <th className="r">Median</th>
                <th className="r">90th pct</th>
                <th className="r">Max</th>
              </tr>
            </thead>
            <tbody>
              {stats.map((s) => (
                <tr key={s.tag}>
                  <th>{s.tag}</th>
                  <td className="r">{s.n}</td>
                  <td className="r">{seconds(s.min)}</td>
                  <td className="r">{seconds(s.median)}</td>
                  <td className="r">{seconds(s.p90)}</td>
                  <td className="r">{seconds(s.max)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export function workerLoad(attempts: Attempt[], started: number, until: number) {
  const workers = new Map<string, { slots: Set<number>; busy: number; attempts: number; failed: number; lost: number; running: number }>();
  for (const a of attempts) {
    const name = a.worker ?? "?";
    const w = workers.get(name) ?? { slots: new Set<number>(), busy: 0, attempts: 0, failed: 0, lost: 0, running: 0 };
    w.slots.add(a.slot ?? 0);
    w.attempts += 1;
    if (a.outcome === "failed") w.failed += 1;
    if (a.outcome === "lost") w.lost += 1;
    if (a.outcome === "running") w.running += 1;
    w.busy += durationOf(a, until) ?? 0;
    workers.set(name, w);
  }
  const span = Math.max((until - started) / 1000, 1e-9);
  return [...workers.entries()].map(([name, w]) => ({ name, ...w, slotCount: w.slots.size, share: w.busy / (w.slots.size * span) }));
}

function WorkerLoad() {
  const { detail, attempts } = useExecution();
  const start = t0(attempts, detail.summary.started);
  const until = detail.summary.ended ? new Date(detail.summary.ended).getTime() : detail.summary.state === "running" ? Date.now() : new Date(detail.summary.last_change ?? Date.now()).getTime();
  const rows = workerLoad(attempts, start, until);
  return (
    <Card title="Load per worker" sub="Time its slots spent running attempts, over the run's length.">
      {rows.length === 0 ? (
        <Empty>No attempt yet.</Empty>
      ) : (
        <div className="tw">
          <table className="t">
            <thead>
              <tr>
                <th>Worker</th>
                <th className="r">Slots used</th>
                <th className="r">Attempts</th>
                <th style={{ width: "40%" }}>Busy</th>
                <th className="r">Failed</th>
                <th className="r">Lost</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((w) => (
                <tr key={w.name}>
                  <th>{w.name}</th>
                  <td className="r">{w.slotCount}</td>
                  <td className="r">{w.attempts}</td>
                  <td>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <div className="bar grow" role="img" aria-label={`busy ${Math.round(100 * w.share)}%`}>
                        <span style={{ width: `${Math.min(100, 100 * w.share)}%`, background: "#2370cd" }} />
                      </div>
                      <span className="num">{Math.round(100 * w.share)}%</span>
                    </div>
                  </td>
                  <td className="r">{w.failed ? <span style={{ color: FAILED }}>× {w.failed}</span> : 0}</td>
                  <td className="r">{w.lost}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Failures({ base }: { base: string }) {
  const { attempts } = useExecution();
  const bad = attempts.filter((a) => a.outcome !== "succeeded" && a.outcome !== "running");
  return (
    <Card title="Failures and retries" sub={bad.length ? `${count(bad.length, "attempt")} did not succeed` : undefined}>
      {bad.length === 0 ? (
        <Empty>Every attempt that ended succeeded.</Empty>
      ) : (
        <div className="tw" style={{ maxHeight: 320 }}>
          <table className="t">
            <thead>
              <tr>
                <th>Activation</th>
                <th>Activity</th>
                <th className="r">Attempt</th>
                <th>Worker</th>
                <th>Outcome</th>
                <th className="r">Exit</th>
                <th>Why</th>
              </tr>
            </thead>
            <tbody>
              {bad.slice(0, 200).map((a) => (
                <tr key={`${a.taskid}/${a.attempt}`}>
                  <td>
                    <Link to={`${base}/a/${a.taskid}`}>#{a.taskid}</Link>
                  </td>
                  <td>{a.activity}</td>
                  <td className="r">{a.attempt}</td>
                  <td>
                    {a.worker}
                    {a.slot !== null ? `, slot ${a.slot}` : ""}
                  </td>
                  <td>
                    <StatePill state={a.outcome} />
                  </td>
                  <td className="r">{a.exit_status ?? "–"}</td>
                  <td className="wrap-text">{a.error}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
