import { useQueries } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { get, paths, useGet, type ExecutionSummary, type WorkflowSummary } from "../api";
import { Card, Empty, Loading, Problem, StatePill } from "../components/ui";
import { dateTime, percent, seconds } from "../format";

export function ExecutionsPage() {
  const workflows = useGet<WorkflowSummary[]>(paths.workflows, { refetchInterval: 5000 });
  const [params, setParams] = useSearchParams();
  const only = params.get("w");
  const shown = (workflows.data ?? []).filter((w) => !w.error && (!only || w.id === only) && w.executions > 0);
  const lists = useQueries({
    queries: shown.map((w) => ({
      queryKey: [paths.executions(w.id)],
      queryFn: () => get<ExecutionSummary[]>(paths.executions(w.id)),
      refetchInterval: (q: { state: { data?: ExecutionSummary[] } }) =>
        (q.state.data ?? []).some((x) => x.state === "running") ? 2000 : 5000,
    })),
  });
  const rows = shown.flatMap((w, i) => (lists[i].data ?? []).map((x) => ({ w, x })));
  rows.sort((a, b) => String(b.x.started ?? "").localeCompare(String(a.x.started ?? "")));

  return (
    <>
      <div className="xh">
        <div className="xrow">
          <h1>Executions</h1>
          <div className="acts">
            <select className="in" aria-label="Workflow" value={only ?? ""} onChange={(e) => setParams(e.target.value ? { w: e.target.value } : {})}>
              <option value="">All workflows</option>
              {(workflows.data ?? []).filter((w) => !w.error).map((w) => (
                <option key={w.id} value={w.id}>
                  {w.tag}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="sub">Each run of a workflow under an execution tag, as its provenance records it, newest first.</div>
      </div>
      <Card>
        <Problem error={workflows.error} />
        {workflows.isLoading || lists.some((l) => l.isLoading) ? (
          <Loading />
        ) : rows.length === 0 ? (
          <Empty>No executions yet. Run a workflow from the Workflows page or with scicumulus run.</Empty>
        ) : (
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  <th>Execution</th>
                  <th>Workflow</th>
                  <th>State</th>
                  <th>Started</th>
                  <th className="r">Took</th>
                  <th className="r">Activations</th>
                  <th className="r">Finished</th>
                  <th className="r">With error</th>
                  <th className="r">Attempts</th>
                  <th>Workers</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ w, x }) => (
                  <tr key={`${w.id}/${x.id}`}>
                    <th>
                      <Link to={`/w/${encodeURIComponent(w.id)}/e/${x.id}`}>{x.tag}</Link>
                    </th>
                    <td>{w.tag}</td>
                    <td>
                      <StatePill state={x.state} />
                    </td>
                    <td>{dateTime(x.started)}</td>
                    <td className="r">{seconds(x.elapsed)}</td>
                    <td className="r">{x.activations}</td>
                    <td className="r">
                      {x.finished} <span className="sub">{percent(x.finished, x.activations)}</span>
                    </td>
                    <td className="r">{x.failed ? <span className="pill p-err">× {x.failed}</span> : 0}</td>
                    <td className="r">{x.attempts}</td>
                    <td>{x.workers.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
