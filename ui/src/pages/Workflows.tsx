import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { paths, post, useGet, type Info, type RunIn, type RunOut, type WorkflowDetail, type WorkflowSummary } from "../api";
import { Card, Code, Empty, Loading, Problem, StatePill } from "../components/ui";
import { ago, seconds } from "../format";

export function WorkflowsPage() {
  const workflows = useGet<WorkflowSummary[]>(paths.workflows, { refetchInterval: 5000 });
  const info = useGet<Info>(paths.info);
  const [params, setParams] = useSearchParams();
  const chosen = params.get("run");
  const list = workflows.data ?? [];

  return (
    <>
      <div className="xh">
        <div className="xrow">
          <h1>Workflows</h1>
          <div className="acts">
            <Link className="btn" to="/editor?new=1">
              New workflow
            </Link>
          </div>
        </div>
        <div className="sub">
          SciCumulus.xml files found in {info.data?.folders.join(", ") ?? "…"}. Files in the original format are read as
          they are; what was repaired on reading is listed with each.
        </div>
      </div>
      <Card title="Workflows" sub={workflows.data ? `${list.length} found` : undefined}>
        <Problem error={workflows.error} />
        {workflows.isLoading ? (
          <Loading />
        ) : list.length === 0 ? (
          <Empty>No SciCumulus.xml under these folders. Start scicumulus ui in a folder that has workflows, or create one.</Empty>
        ) : (
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  <th>Workflow</th>
                  <th>Activities and model</th>
                  <th className="r">Executions</th>
                  <th>Last execution</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {list.map((w) => (
                  <tr key={w.id} className={w.id === chosen ? "sel" : ""}>
                    <th>
                      {w.tag ?? w.id}
                      <div className="sub mono" style={{ fontWeight: 400 }}>
                        {w.file}
                      </div>
                    </th>
                    <td>
                      {w.error ? (
                        <span className="pill p-err">× cannot be read</span>
                      ) : (
                        <>
                          {w.activities.map((a) => a.operator).join(" → ")}
                          <div className="sub">{w.model}</div>
                        </>
                      )}
                    </td>
                    <td className="r">{w.executions}</td>
                    <td>
                      {w.last_execution ? (
                        <>
                          <Link to={`/w/${encodeURIComponent(w.id)}/e/${w.last_execution.id}`}>{w.last_execution.tag}</Link>{" "}
                          <StatePill state={w.last_execution.state} /> <span className="sub">{ago(w.last_execution.last_change)}</span>
                        </>
                      ) : (
                        <span className="sub">never run</span>
                      )}
                    </td>
                    <td>
                      <div className="toolbar" style={{ flexWrap: "nowrap" }}>
                        {!w.error && (
                          <Link className="btn small" to={`/editor/${encodeURIComponent(w.id)}`}>
                            Edit
                          </Link>
                        )}
                        {!w.error && info.data?.runs_allowed && (
                          <button type="button" className="btn small" onClick={() => setParams({ run: w.id })}>
                            Run
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.filter((w) => w.error).map((w) => (
          <div key={w.id} className="note err">
            {w.file}: {w.error}
          </div>
        ))}
      </Card>
      {info.data?.runs_allowed && list.length > 0 && (
        <RunForm workflows={list.filter((w) => !w.error)} chosen={chosen} onChoose={(id) => setParams({ run: id })} />
      )}
      <Runs />
    </>
  );
}

type Mode = RunIn["mode"];

function RunForm({ workflows, chosen, onChoose }: { workflows: WorkflowSummary[]; chosen: string | null; onChoose: (id: string) => void }) {
  const wid = chosen && workflows.some((w) => w.id === chosen) ? chosen : workflows[0].id;
  const detail = useGet<WorkflowDetail>(paths.workflow(wid));
  const [execTag, setExecTag] = useState("");
  const [restart, setRestart] = useState(false);
  const [mode, setMode] = useState<Mode>("local");
  const [cores, setCores] = useState("");
  const [listen, setListen] = useState("");
  const [provider, setProvider] = useState("docker");
  const [workers, setWorkers] = useState("2");
  const [acceptCost, setAcceptCost] = useState(false);
  const client = useQueryClient();
  const navigate = useNavigate();

  useEffect(() => {
    if (detail.data) setExecTag(detail.data.execution.exec_tag);
  }, [detail.data]);

  const start = useMutation({
    mutationFn: (body: RunIn) => post<RunOut>(paths.startRun(wid), body),
    onSuccess: () => {
      client.invalidateQueries();
    },
  });

  const submit = () =>
    start.mutate({
      exec_tag: execTag || null,
      restart,
      mode,
      cores: cores ? Number(cores) : null,
      listen: listen || null,
      provider: mode === "cloud" ? provider : null,
      workers: mode === "cloud" && workers ? Number(workers) : null,
      options: {},
      accept_cost: acceptCost,
    });

  const d = detail.data;
  const summary = workflows.find((w) => w.id === wid);
  const sameTag = summary?.last_execution?.tag === execTag;

  return (
    <Card title="Run a workflow" sub="The interface runs the same command you would type; it never writes provenance itself.">
      <div className="form">
        <label className="field">
          <span className="fl">Workflow file</span>
          <select className="in" value={wid} onChange={(e) => onChoose(e.target.value)}>
            {workflows.map((w) => (
              <option key={w.id} value={w.id}>
                {w.file}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="fl">Execution tag</span>
          <input className="in" value={execTag} onChange={(e) => setExecTag(e.target.value)} />
          <span className="hint">The same tag again resumes that execution.</span>
        </label>
        <div className="field">
          <span className="fl">Model</span>
          <div className="in" style={{ display: "flex", alignItems: "center" }}>
            {d?.execution.exec_model ?? "…"}
          </div>
          <span className="hint">From the file: change it in the editor.</span>
        </div>
        <label className="field">
          <span className="fl">{mode === "cloud" ? "Slots per worker" : mode === "cluster" ? "Slots" : "Activations at once"}</span>
          <input
            className="in"
            type="number"
            min={1}
            placeholder={d?.execution.cores ? `cores="${d.execution.cores}"` : "one per CPU"}
            value={cores}
            onChange={(e) => setCores(e.target.value)}
            disabled={mode === "cluster"}
          />
          <span className="hint">{mode === "cluster" ? "Each worker brings its own slots." : "Empty: the file's cores, else one per CPU."}</span>
        </label>
      </div>
      <div className="field">
        <span className="fl">Where it runs</span>
        <div className="choices" role="radiogroup" aria-label="Where it runs">
          {(
            [
              ["local", "Local", "This machine only. Provenance in an SQLite file in the experiment folder, unless the interface was started with --db."],
              ["cluster", "Cluster", "Starts a coordinator; start workers with scicumulus worker HOST:PORT (or docker compose). Input files must be where the workers see them."],
              ["cloud", "Cloud", "A provider starts the workers (static hosts over SSH, Docker, or AWS EC2) and stops them at the end."],
            ] as [Mode, string, string][]
          ).map(([value, title, text]) => (
            <label key={value} className={`choice${mode === value ? " on" : ""}`}>
              <input type="radio" name="mode" value={value} checked={mode === value} onChange={() => setMode(value)} />
              <div>
                <b>{title}</b>
                <span>{text}</span>
              </div>
            </label>
          ))}
        </div>
      </div>
      {mode !== "local" && (
        <div className="form">
          <label className="field">
            <span className="fl">Coordinator address</span>
            <input className="in mono" placeholder="0.0.0.0:50051" value={listen} onChange={(e) => setListen(e.target.value)} />
          </label>
          {mode === "cloud" && (
            <>
              <label className="field">
                <span className="fl">Provider</span>
                <select className="in" value={provider} onChange={(e) => setProvider(e.target.value)}>
                  <option value="docker">Docker</option>
                  <option value="static">Static hosts (SSH)</option>
                  <option value="aws">AWS EC2</option>
                </select>
              </label>
              <label className="field">
                <span className="fl">Workers</span>
                <input className="in" type="number" min={1} value={workers} onChange={(e) => setWorkers(e.target.value)} />
                <span className="hint">The fixed sizer starts this many machines.</span>
              </label>
              {provider === "aws" && (
                <label className="check">
                  <input type="checkbox" checked={acceptCost} onChange={(e) => setAcceptCost(e.target.checked)} />
                  Start machines that cost money (--yes)
                </label>
              )}
            </>
          )}
        </div>
      )}
      <label className="check">
        <input type="checkbox" checked={restart} onChange={(e) => setRestart(e.target.checked)} />
        Delete the execution with this tag first and start over (--restart)
      </label>
      {sameTag && !restart && <div className="note">An execution tagged {execTag} exists: running it again resumes it.</div>}
      {d && d.summary.repairs.length > 0 && (
        <div className="note warn">
          <b>
            {d.summary.repairs.length} fix{d.summary.repairs.length === 1 ? "" : "es"} for the old format, no errors.
          </b>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {d.summary.repairs.map((r, i) => (
              <li key={i}>{r.message}</li>
            ))}
          </ul>
        </div>
      )}
      <Problem error={start.error} />
      <div className="toolbar">
        <button type="button" className="btn primary" onClick={submit} disabled={start.isPending || !execTag}>
          Run {summary?.tag}
        </button>
        {start.data && (
          <span className="sub">
            Started run {start.data.id}.{" "}
            <button type="button" className="btn link" onClick={() => navigate(`/executions?w=${encodeURIComponent(wid)}`)}>
              See its execution
            </button>
          </span>
        )}
      </div>
    </Card>
  );
}

function Runs() {
  const runs = useGet<RunOut[]>(paths.runs, { refetchInterval: (q) => ((q.state.data ?? []).some((r) => r.exit_status === null) ? 1000 : false) });
  const client = useQueryClient();
  const stop = useMutation({
    mutationFn: (id: number) => post<RunOut>(paths.stopRun(id), {}),
    onSuccess: () => client.invalidateQueries({ queryKey: [paths.runs] }),
  });
  const [open, setOpen] = useState<number | null>(null);
  const list = runs.data ?? [];
  if (!list.length) return null;
  return (
    <Card title="Started from this interface" sub="Their output, newest first. Stopping one interrupts it: run the same tag again to resume.">
      <div className="tw">
        <table className="t">
          <thead>
            <tr>
              <th>#</th>
              <th>Workflow</th>
              <th>Tag</th>
              <th>Mode</th>
              <th>Command</th>
              <th>Took</th>
              <th>Result</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.id} className={open === r.id ? "sel click" : "click"} onClick={() => setOpen(open === r.id ? null : r.id)}>
                <td>{r.id}</td>
                <td>{r.workflow}</td>
                <td>{r.exec_tag}</td>
                <td>{r.mode}</td>
                <td className="mono">{r.command.slice(0, 2).join(" ")} …</td>
                <td>{seconds(((r.ended ? new Date(r.ended).getTime() : Date.now()) - new Date(r.started).getTime()) / 1000, 1)}</td>
                <td>{r.exit_status === null ? <StatePill state="running" /> : <ExitStatus status={r.exit_status} />}</td>
                <td>
                  {r.exit_status === null && (
                    <button
                      type="button"
                      className="btn small danger"
                      onClick={(e) => {
                        e.stopPropagation();
                        stop.mutate(r.id);
                      }}
                    >
                      Stop
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open !== null && (
        <>
          <Code>{list.find((r) => r.id === open)?.command.join(" ")}</Code>
          <Code light>{list.find((r) => r.id === open)?.log || "(no output yet)"}</Code>
        </>
      )}
    </Card>
  );
}

function ExitStatus({ status }: { status: number }) {
  const [cls, text] =
    status === 0 ? ["p-ok", "all finished"] : status === 3 ? ["p-err", "some failed"] : status === 130 ? ["p-warn", "interrupted"] : ["p-err", "stopped"];
  return (
    <span className={`pill ${cls}`}>
      {cls === "p-err" ? "×" : <span className="dot" />} exit {status}: {text}
    </span>
  );
}
