import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Outlet, useOutletContext, useParams } from "react-router";
import { paths, post, useGet, useLiveExecution, type Attempt, type ExecutionDetail, type RunOut, type WorkflowDetail } from "../api";
import { Loading, Problem, StatePill } from "../components/ui";
import { ago, clock, seconds } from "../format";

export type ExecutionContext = {
  wid: string;
  eid: number;
  detail: ExecutionDetail;
  attempts: Attempt[];
  tags: string[];
};

export function useExecution(): ExecutionContext {
  return useOutletContext<ExecutionContext>();
}

export function useIds() {
  const { wid = "", eid = "0" } = useParams();
  return { wid, eid: Number(eid) };
}

export function ExecutionPage() {
  const { wid, eid } = useIds();
  const detail = useGet<ExecutionDetail>(paths.execution(wid, eid));
  const attempts = useGet<Attempt[]>(paths.attempts(wid, eid));
  const live = detail.data?.summary.state === "running" || detail.data?.summary.state === "unfinished";
  useLiveExecution(wid, eid, live);

  if (detail.error) return <Problem error={detail.error} />;
  if (!detail.data || !attempts.data) return <Loading what="Loading the execution" />;
  const d = detail.data;
  const tags = d.activities.map((a) => a.tag);
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;
  return (
    <>
      <ExecutionHeader wid={wid} detail={d} />
      <nav className="tabs" aria-label="Execution">
        <NavLink end to={base} className={({ isActive }) => (isActive ? "active" : "")}>
          Overview
        </NavLink>
        <NavLink to={`${base}/timeline`} className={({ isActive }) => (isActive ? "active" : "")}>
          Timeline
        </NavLink>
        <NavLink to={`${base}/relations`} className={({ isActive }) => (isActive ? "active" : "")}>
          Relations
        </NavLink>
      </nav>
      <Outlet context={{ wid, eid, detail: d, attempts: attempts.data, tags } satisfies ExecutionContext} />
    </>
  );
}

export function ExecutionHeader({ wid, detail, extra }: { wid: string; detail: ExecutionDetail; extra?: React.ReactNode }) {
  const s = detail.summary;
  const workflow = useGet<WorkflowDetail>(paths.workflow(wid), { staleTime: 60_000 });
  const client = useQueryClient();
  const stop = useMutation({
    mutationFn: (run: RunOut) => post<RunOut>(paths.stopRun(run.id), {}),
    onSuccess: () => client.invalidateQueries(),
  });
  const mode = s.workers.length === 0 ? "–" : s.workers.every((w) => w === "local") ? "local" : `${s.workers.length} worker${s.workers.length === 1 ? "" : "s"}`;
  return (
    <div className="xh">
      <div className="crumb">
        <Link to={`/executions?w=${encodeURIComponent(wid)}`}>Executions</Link> / {workflow.data?.summary.tag ?? wid}
        {extra}
      </div>
      <div className="xrow">
        <h1>{s.tag}</h1>
        <StatePill state={s.state} />
        <div className="acts">
          <Link className="btn" to={`/provenance?w=${encodeURIComponent(wid)}&e=${s.id}`}>
            Query provenance
          </Link>
          <Link className="btn" to={`/compare?w=${encodeURIComponent(wid)}&b=${s.id}`}>
            Compare
          </Link>
          {detail.run && detail.run.exit_status === null && (
            <button type="button" className="btn danger" onClick={() => stop.mutate(detail.run!)} disabled={stop.isPending}>
              Stop
            </button>
          )}
        </div>
      </div>
      <div className="meta">
        <span>
          Workflow <b>{workflow.data?.summary.tag ?? wid}</b>
        </span>
        <span>
          Ran on <b>{mode}</b>
        </span>
        <span>
          Model <b>{detail.exec_model}</b> <span className="sub">(from the file)</span>
        </span>
        <span>
          max_failure <b>{detail.max_failure ?? "–"}</b>
        </span>
        {detail.reliability !== null && (
          <span>
            reliability <b>{detail.reliability}</b>
          </span>
        )}
        {detail.redundancy && (
          <span>
            <b>redundancy on</b>
          </span>
        )}
        <span>
          Started <b>{clock(s.started)}</b>
        </span>
        <span>
          {s.state === "running" ? "Elapsed" : "Took"} <b>{seconds(s.elapsed)}</b>
        </span>
        {s.state === "unfinished" && (
          <span>
            Last change <b>{ago(s.last_change)}</b> <span className="sub">(not started from here: it may still run elsewhere, or have stopped)</span>
          </span>
        )}
        <span>
          <b>
            {s.finished} of {s.activations}
          </b>{" "}
          activations finished
        </span>
      </div>
    </div>
  );
}
