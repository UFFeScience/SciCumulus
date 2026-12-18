import * as Plot from "@observablehq/plot";
import { useCallback, useMemo, useState } from "react";
import { Link } from "react-router";
import type { Attempt } from "../api";
import { activityColors, FAILED, NEUTRAL } from "../colors";
import { PlotChart } from "../components/Plot";
import { Card, Empty, Keys, Seg, StatePill } from "../components/ui";
import { mean, seconds, stdev } from "../format";
import { useExecution } from "./Execution";
import { durationOf, t0, workerLoad } from "./Overview";

/** The original's rule for a slow attempt (used for redundancy): mean + 2.33 standard deviations. */
export const SLOW_SIGMAS = 2.33;

type Bar = {
  key: string;
  lane: string;
  start: number;
  end: number;
  activity: string;
  outcome: string;
  attempt: Attempt;
  slow: boolean;
};

export function slowThresholds(attempts: Attempt[], tags: string[]) {
  return tags.map((tag) => {
    const values = attempts.filter((a) => a.activity === tag && a.outcome === "succeeded").map((a) => durationOf(a) ?? 0);
    const m = mean(values);
    const sd = stdev(values);
    const threshold = m !== null && sd !== null ? m + SLOW_SIGMAS * sd : null;
    const slower = threshold === null ? [] : attempts.filter((a) => a.activity === tag && a.outcome === "succeeded" && (durationOf(a) ?? 0) > threshold);
    return { tag, n: values.length, mean: m, sd, threshold, slower };
  });
}

export function Timeline() {
  const { wid, eid, detail, attempts, tags } = useExecution();
  const colors = activityColors(tags);
  const [shown, setShown] = useState<Set<string>>(() => new Set(tags));
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [rows, setRows] = useState<"slots" | "activations">("slots");
  const [selected, setSelected] = useState<string | null>(null);
  const start = t0(attempts, detail.summary.started);
  const now = Date.now();
  const slow = useMemo(() => slowThresholds(attempts, tags), [attempts, tags]);
  const slowKeys = useMemo(() => new Set(slow.flatMap((s) => s.slower.map((a) => `${a.taskid}/${a.attempt}`))), [slow]);

  const bars: Bar[] = useMemo(
    () =>
      attempts
        .filter((a) => a.started && shown.has(a.activity) && (!onlyFailed || (a.outcome !== "succeeded" && a.outcome !== "running")))
        .map((a) => {
          const begin = (new Date(a.started!).getTime() - start) / 1000;
          return {
            key: `${a.taskid}/${a.attempt}`,
            lane: rows === "slots" ? `${a.worker ?? "?"} · ${a.slot ?? 0}` : `#${a.taskid}`,
            start: begin,
            end: begin + (durationOf(a, now) ?? 0),
            activity: a.activity,
            outcome: a.outcome,
            attempt: a,
            slow: slowKeys.has(`${a.taskid}/${a.attempt}`),
          };
        }),
    [attempts, shown, onlyFailed, rows, start, now, slowKeys],
  );
  const lanes = useMemo(() => [...new Set(bars.map((b) => b.lane))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true })), [bars]);
  const lost = bars.filter((b) => b.outcome === "lost");
  const sel = bars.find((b) => b.key === selected);

  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: Math.min(40 + 18 * lanes.length, 900),
      marginLeft: rows === "slots" ? 120 : 60,
      x: { label: "seconds since start", grid: true },
      y: { label: null, domain: lanes, tickSize: 0 },
      marks: [
        Plot.barX(bars, {
          x1: "start",
          x2: "end",
          y: "lane",
          fill: (d: Bar) => (d.outcome === "failed" ? FAILED : d.outcome === "lost" || d.outcome === "interrupted" ? NEUTRAL : colors.get(d.activity)),
          fillOpacity: (d: Bar) => (d.outcome === "running" ? 0.45 : 1),
          stroke: (d: Bar) => (d.key === selected ? "#15181D" : "white"),
          strokeWidth: (d: Bar) => (d.key === selected ? 2 : 1),
          insetTop: 2,
          insetBottom: 2,
          rx: 2,
        }),
        Plot.barX(
          bars.filter((b) => b.slow && b.key !== selected),
          { x1: "start", x2: "end", y: "lane", fill: "none", stroke: "#15181D", strokeDasharray: "3,2", insetTop: 2, insetBottom: 2, rx: 2 },
        ),
        Plot.text(
          bars.filter((b) => b.outcome === "failed"),
          { x: "end", y: "lane", text: () => "×", dx: 6, fill: FAILED, fontWeight: 700, fontSize: 13 },
        ),
        Plot.ruleX(lost, { x: "end", stroke: FAILED, strokeDasharray: "2,3", strokeOpacity: 0.7 }),
        Plot.tip(
          bars,
          Plot.pointer({
            x1: "start",
            x2: "end",
            y: "lane",
            title: (d: Bar) =>
              `${d.activity} #${d.attempt.taskid}, attempt ${d.attempt.attempt}\n${d.attempt.worker}, slot ${d.attempt.slot}\n${seconds(d.start)} → ${seconds(d.end)} (${seconds(d.end - d.start)})\n${d.outcome}${d.attempt.error ? `: ${d.attempt.error}` : ""}${d.slow ? "\nslow: above mean + 2.33 sd" : ""}`,
          }),
        ),
      ],
    }),
    [bars, lanes, rows, colors, selected, lost],
  );

  const pick = useCallback((value: unknown) => {
    if (value && typeof value === "object" && "key" in value) setSelected((value as Bar).key);
  }, []);

  const load = workerLoad(attempts, start, detail.summary.ended ? new Date(detail.summary.ended).getTime() : now);
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;

  return (
    <>
      <Card>
        <div className="toolbar">
          <span className="fl">Show</span>
          {tags.map((t) => (
            <label key={t} className="check">
              <input
                type="checkbox"
                checked={shown.has(t)}
                onChange={(e) => {
                  const next = new Set(shown);
                  if (e.target.checked) next.add(t);
                  else next.delete(t);
                  setShown(next);
                }}
              />
              {t}
            </label>
          ))}
          <label className="check">
            <input type="checkbox" checked={onlyFailed} onChange={(e) => setOnlyFailed(e.target.checked)} />
            Only attempts that did not succeed
          </label>
          <span className="fl" style={{ marginLeft: 12 }}>
            Rows
          </span>
          <Seg label="Rows" value={rows} options={[["slots", "Worker slots"], ["activations", "Activations"]]} onChange={setRows} />
        </div>
      </Card>
      <div className="split">
        <Card title="Attempts per worker slot" sub="Click a bar for its details. Lighter: still running. Dashed outline: slow attempt.">
          <Keys
            tags={tags}
            failed
            extra={
              <>
                <span className="key">
                  <span className="sw" style={{ background: NEUTRAL }} />
                  lost or interrupted
                </span>
                {lost.length > 0 && (
                  <span className="key">
                    <span style={{ borderLeft: `2px dashed ${FAILED}`, height: 12 }} /> worker stopped answering
                  </span>
                )}
              </>
            }
          />
          {bars.length === 0 ? (
            <Empty>No attempt matches.</Empty>
          ) : (
            <PlotChart make={make} label="Attempts over time, one row per worker slot" onPick={pick} />
          )}
        </Card>
        <Card title="Selected">
          {sel ? (
            <>
              <div className="meta" style={{ flexDirection: "column" }}>
                <span>
                  <b>
                    {sel.activity} #{sel.attempt.taskid}
                  </b>
                  , attempt {sel.attempt.attempt}
                </span>
                <span>
                  {sel.attempt.worker}, slot {sel.attempt.slot} {sel.attempt.machine ? `(${sel.attempt.machine})` : ""}
                </span>
                <span>
                  {seconds(sel.start)} → {seconds(sel.end)}, took <b>{seconds(sel.end - sel.start)}</b>
                </span>
                <span>
                  <StatePill state={sel.outcome} /> {sel.attempt.exit_status !== null ? `exit ${sel.attempt.exit_status}` : ""}
                </span>
                {sel.attempt.error && <span>{sel.attempt.error}</span>}
                {sel.slow && <span className="pill p-warn">slow: above mean + 2.33 sd</span>}
              </div>
              <Link className="btn" to={`${base}/a/${sel.attempt.taskid}`}>
                Open activation
              </Link>
            </>
          ) : (
            <Empty>Click an attempt in the chart.</Empty>
          )}
        </Card>
      </div>
      <div className="row">
        <Card title="By worker" sub="The same attempts as the chart, counted per worker.">
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  <th>Worker</th>
                  <th className="r">Attempts</th>
                  <th className="r">Failed</th>
                  <th className="r">Lost</th>
                  <th className="r">Running</th>
                  <th className="r">Busy</th>
                </tr>
              </thead>
              <tbody>
                {load.map((w) => (
                  <tr key={w.name}>
                    <th>{w.name}</th>
                    <td className="r">{w.attempts}</td>
                    <td className="r">{w.failed}</td>
                    <td className="r">{w.lost}</td>
                    <td className="r">{w.running}</td>
                    <td className="r">{Math.round(100 * w.share)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="Slow attempts" sub="Rule from the original: slower than mean + 2.33 std dev of the activity's finished attempts.">
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  <th>Activity</th>
                  <th className="r">Mean</th>
                  <th className="r">Std dev</th>
                  <th className="r">Threshold</th>
                  <th className="r">Slower</th>
                </tr>
              </thead>
              <tbody>
                {slow.map((s) => (
                  <tr key={s.tag}>
                    <th>{s.tag}</th>
                    <td className="r">{seconds(s.mean)}</td>
                    <td className="r">{seconds(s.sd)}</td>
                    <td className="r">{seconds(s.threshold)}</td>
                    <td className="r">
                      {s.slower.length
                        ? s.slower.slice(0, 5).map((a) => (
                            <Link key={a.taskid} to={`${base}/a/${a.taskid}`} style={{ marginLeft: 6 }}>
                              #{a.taskid}
                            </Link>
                          ))
                        : 0}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="sub">
            Redundancy is {detail.redundancy ? "on: slow attempts get a copy on another slot, and the first to finish wins" : "off in this workflow, so slow attempts are only flagged here, not started again"}.
          </div>
        </Card>
      </div>
    </>
  );
}
