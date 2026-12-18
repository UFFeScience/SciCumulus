import * as Plot from "@observablehq/plot";
import { useCallback, useState } from "react";
import { Link, useParams } from "react-router";
import { paths, useGet, type ActivationDetail, type ExecutionDetail, type FileContent, type TupleOut } from "../api";
import { FAILED } from "../colors";
import { PlotChart } from "../components/Plot";
import { Card, Code, Empty, Loading, Problem, StatePill } from "../components/ui";
import { bytes, cell, clock, seconds } from "../format";
import { ExecutionHeader, useIds } from "./Execution";
import { durationOf } from "./Overview";

export function ActivationPage() {
  const { wid, eid } = useIds();
  const { taskid = "0" } = useParams();
  const execution = useGet<ExecutionDetail>(paths.execution(wid, eid));
  const detail = useGet<ActivationDetail>(paths.activation(wid, eid, Number(taskid)));
  const [file, setFile] = useState<string | null>(null);
  if (detail.error) return <Problem error={detail.error} />;
  if (!detail.data || !execution.data) return <Loading what="Loading the activation" />;
  const a = detail.data;
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;
  const last = a.attempts.at(-1);
  const input = a.inputs[0];
  const ik = input?.rows[0]?.[0];

  return (
    <>
      <ExecutionHeader
        wid={wid}
        detail={execution.data}
        extra={
          <>
            {" "}
            / <Link to={base}>{execution.data.summary.tag}</Link> / {a.activity}
          </>
        }
      />
      <Card>
        <div className="xrow">
          <h1 style={{ fontSize: 17 }}>Activation #{a.taskid}</h1>
          <StatePill state={a.status} />
          <div className="acts">
            <Link className="btn" to={`${base}/timeline`}>
              Show in timeline
            </Link>
          </div>
        </div>
        <div className="meta">
          <span>
            Activity <b>{a.activity}</b> ({a.operator})
          </span>
          {ik !== undefined && (
            <span>
              Input <b>ik {cell(ik)}</b>
              {input.rows.length > 1 ? ` to ${cell(input.rows.at(-1)?.[0])}` : ""}
            </span>
          )}
          <span>
            Attempts{" "}
            <b>
              {a.attempts.length} of {a.max_failure ?? "?"}
            </b>
          </span>
          <span>
            Last exit code <b>{a.exit_status ?? "–"}</b>
          </span>
          {last && (
            <span>
              Last worker <b>{last.worker}</b>
            </span>
          )}
          <span>
            Took <b>{seconds(a.started && a.ended ? (new Date(a.ended).getTime() - new Date(a.started).getTime()) / 1000 : null)}</b>
          </span>
        </div>
      </Card>
      <Attempts detail={a} />
      <div className="row">
        <Card title="Data" sub="The tuples it read and wrote.">
          {a.inputs.map((t) => (
            <Tuples key={`i${t.relation}`} title={`Input tuple${t.rows.length === 1 ? "" : "s"}, relation ${t.relation}`} tuples={t} />
          ))}
          {a.outputs.length ? (
            a.outputs.map((t) => <Tuples key={`o${t.relation}`} title={`Output tuple${t.rows.length === 1 ? "" : "s"}, relation ${t.relation}`} tuples={t} />)
          ) : (
            <div className="note">{a.status === "FINISHED_WITH_ERROR" ? "× No output: it ended with an error, so the next activity gets no tuple from it." : "No output tuple yet."}</div>
          )}
          <Link to={`/provenance?w=${encodeURIComponent(wid)}&e=${eid}&sql=${encodeURIComponent(`SELECT * FROM public.eactivation_attempt WHERE taskid = ${a.taskid}`)}`}>
            Open in Provenance
          </Link>
        </Card>
        <Card title="Command" sub={a.workspace ? <span className="mono">{a.workspace}</span> : undefined}>
          <div className="fl">Declared in SciCumulus.xml</div>
          <Code light>{a.declared_command}</Code>
          {a.template && (
            <div className="sub">
              Template folder <span className="mono">{a.template}</span>, copied into the workspace and instrumented.
            </div>
          )}
          <div className="fl">As run, after instrumentation</div>
          <Code>{a.command ?? "(not run yet)"}</Code>
          <div className="fl">Standard output (EResult.txt)</div>
          <Code light>{a.stdout || "(empty)"}</Code>
          <div className="fl">Standard error (EErr.txt)</div>
          <Code light>{a.stderr || "(empty)"}</Code>
        </Card>
      </div>
      <Card title="Workspace files" sub="Files in the activation's folder; those listed in efile are marked.">
        {a.workspace_note ? (
          <div className="note">{a.workspace_note}</div>
        ) : a.files.length === 0 ? (
          <Empty>The workspace is empty.</Empty>
        ) : (
          <div className="split">
            <div className="tw">
              <table className="t">
                <thead>
                  <tr>
                    <th>File</th>
                    <th className="r">Size</th>
                    <th>efile</th>
                  </tr>
                </thead>
                <tbody>
                  {a.files.map((f) => (
                    <tr key={f.path} className={`click${file === f.path ? " sel" : ""}`} onClick={() => setFile(f.path)}>
                      <td className="mono">{f.path}</td>
                      <td className="r">{bytes(f.size)}</td>
                      <td>
                        {f.recorded ? [f.field && `field ${f.field}`, f.operation, f.template && "template", f.instrumented && "instrumented"].filter(Boolean).join(", ") || "yes" : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>{file ? <FileView wid={wid} eid={eid} taskid={a.taskid} path={file} /> : <Empty>Click a file to read it.</Empty>}</div>
          </div>
        )}
      </Card>
    </>
  );
}

function Attempts({ detail }: { detail: ActivationDetail }) {
  const rows = detail.attempts;
  const origin = rows[0]?.started ? new Date(rows[0].started).getTime() : 0;
  const make = useCallback(
    (): Plot.PlotOptions => ({
      height: 40 + 22 * rows.length,
      marginLeft: 70,
      x: { label: "seconds since the first attempt", grid: true },
      y: { label: null, domain: rows.map((r) => `attempt ${r.attempt}`) },
      marks: [
        Plot.barX(
          rows.filter((r) => r.started),
          {
            x1: (r) => (new Date(r.started!).getTime() - origin) / 1000,
            x2: (r) => (new Date(r.started!).getTime() - origin) / 1000 + (durationOf(r) ?? 0),
            y: (r) => `attempt ${r.attempt}`,
            fill: (r) => (r.outcome === "failed" ? FAILED : r.outcome === "succeeded" ? "#257de0" : "#9AA3B0"),
            insetTop: 3,
            insetBottom: 3,
            rx: 2,
          },
        ),
        Plot.text(
          rows.filter((r) => r.outcome === "failed" && r.started),
          { x: (r) => (new Date(r.started!).getTime() - origin) / 1000 + (durationOf(r) ?? 0), y: (r) => `attempt ${r.attempt}`, text: () => "×", dx: 6, fill: FAILED, fontWeight: 700 },
        ),
      ],
    }),
    [rows, origin],
  );
  return (
    <Card
      title="Attempts"
      sub={`max_failure is ${detail.max_failure ?? "?"}: a failed attempt goes back to Ready until the activation has used them all.`}
    >
      {rows.length === 0 ? (
        <Empty>Not attempted yet.</Empty>
      ) : (
        <>
          <PlotChart make={make} label="Attempts of this activation over time" />
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Worker</th>
                  <th>Started</th>
                  <th className="r">Took</th>
                  <th className="r">Exit</th>
                  <th>Outcome</th>
                  <th>Why</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.attempt}>
                    <td>{r.attempt}</td>
                    <td>
                      {r.worker}
                      {r.slot !== null ? `, slot ${r.slot}` : ""}
                    </td>
                    <td>{clock(r.started)}</td>
                    <td className="r">{seconds(durationOf(r))}</td>
                    <td className="r">{r.exit_status ?? "–"}</td>
                    <td>
                      <StatePill state={r.outcome} />
                    </td>
                    <td className="wrap-text">{r.error}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Card>
  );
}

function Tuples({ title, tuples }: { title: string; tuples: TupleOut }) {
  return (
    <div>
      <div className="fl">{title}</div>
      <div className="tw">
        <table className="t">
          <thead>
            <tr>
              {tuples.columns.map((c) => (
                <th key={c} className="r">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tuples.rows.map((r, i) => (
              <tr key={i}>
                {r.map((v, j) => (
                  <td key={j} className="r">
                    {cell(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function FileView({ wid, eid, taskid, path }: { wid: string; eid: number; taskid: number; path: string }) {
  const file = useGet<FileContent>(paths.file(wid, eid, taskid, path));
  if (file.error) return <Problem error={file.error} />;
  if (!file.data) return <Loading />;
  const f = file.data;
  return (
    <>
      <div className="fl mono">
        {f.name} <span className="sub">{bytes(f.size)}</span>
      </div>
      {f.text === null ? <div className="note">Not text: not shown.</div> : <Code light>{f.text || "(empty)"}</Code>}
      {f.truncated && <div className="sub">Only the first 256 KB are shown.</div>}
    </>
  );
}
