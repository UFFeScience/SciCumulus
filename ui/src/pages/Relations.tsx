import { keepPreviousData } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useOutletContext, useParams } from "react-router";
import { get, paths, query, useGet, type LineageStep, type RelationPage } from "../api";
import { Card, Empty, Loading, Problem, StatePill } from "../components/ui";
import { cell, count, csv } from "../format";
import { useExecution, type ExecutionContext } from "./Execution";

const PAGE = 50;

export function Relations() {
  const { wid, eid, detail } = useExecution();
  const { relation: chosen } = useParams();
  const navigate = useNavigate();
  const relations = detail.relations;
  const name = chosen ?? relations[0]?.name;
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;

  return (
    <div className="split">
      <div style={{ display: "flex", flexDirection: "column", gap: 12, minWidth: 0 }}>
        {name ? <RelationCard key={name} name={name} /> : <Empty>This workflow has no relations.</Empty>}
      </div>
      <Card title="Relations" sub="tuples in this execution">
        <div className="tw">
          <table className="t">
            <tbody>
              {relations.map((r) => (
                <tr key={r.name} className={`click${r.name === name ? " sel" : ""}`} onClick={() => navigate(`${base}/relations/${encodeURIComponent(r.name)}`)}>
                  <th className="mono">{r.name}</th>
                  <td className="sub">
                    {r.kind} of {r.activity}
                  </td>
                  <td className="r">{r.tuples}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="sub">A field of type file holds the name of a file in the experiment folder; open the activation that wrote it to read the file.</div>
      </Card>
    </div>
  );
}

function RelationCard({ name }: { name: string }) {
  const { wid, eid } = useExecution();
  const [offset, setOffset] = useState(0);
  const [where, setWhere] = useState("");
  const [applied, setApplied] = useState("");
  const [order, setOrder] = useState("");
  const [desc, setDesc] = useState(false);
  const [lineageKey, setLineageKey] = useState<number | null>(null);
  const url = `${paths.relation(wid, eid, name)}${query({ offset, limit: PAGE, where: applied, order, desc: desc || undefined })}`;
  const page = useGet<RelationPage>(url, { placeholderData: keepPreviousData });
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;
  const p = page.data;
  const output = p?.kind === "Output";
  const keyColumn = output ? 1 : 0;

  useEffect(() => setOffset(0), [applied, order, desc]);

  const download = async () => {
    const all = await get<RelationPage>(`${paths.relation(wid, eid, name)}${query({ limit: 1000, where: applied, order, desc: desc || undefined })}`);
    const blob = new Blob([csv(all.columns, all.rows)], { type: "text/csv" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${name}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <>
      <Card
        title={<span className="mono">{name}</span>}
        sub={
          p && (
            <>
              {p.kind} of {p.activity}, {count(p.total, "tuple")}
              {applied ? " match the filter" : ""}. Table <span className="mono">{p.table}</span>.
            </>
          )
        }
        actions={
          <>
            <Link className="btn small" to={`/provenance?w=${encodeURIComponent(wid)}&e=${eid}&sql=${encodeURIComponent(`SELECT * FROM ${name.toLowerCase()} WHERE ewkfid = ${eid}`)}`}>
              Query in Provenance
            </Link>
            <button type="button" className="btn small" onClick={download} disabled={!p}>
              Download CSV
            </button>
          </>
        }
      >
        <form
          className="toolbar"
          onSubmit={(e) => {
            e.preventDefault();
            setApplied(where.trim());
          }}
        >
          <label className="fl" htmlFor="filter">
            Filter
          </label>
          <input id="filter" className="in mono grow" placeholder="t2 > 300 AND id < 5" value={where} onChange={(e) => setWhere(e.target.value)} />
          <label className="fl" htmlFor="order">
            Sort
          </label>
          <select id="order" className="in" value={order} onChange={(e) => setOrder(e.target.value)}>
            <option value="">{output ? "ok" : "ik"}</option>
            {p?.columns.filter((c) => c !== (output ? "ok" : "ik")).map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <label className="check">
            <input type="checkbox" checked={desc} onChange={(e) => setDesc(e.target.checked)} />
            descending
          </label>
          <button type="submit" className="btn small primary">
            Apply
          </button>
        </form>
        <Problem error={page.error} />
        {p && p.fields.length > 0 && (
          <div className="fields">
            {p.fields.map((f) => (
              <div key={f.name}>
                <div className="fl">
                  {f.name} <span className="sub">{f.type}</span>
                </div>
                <div className="sub">
                  {f.distinct} distinct{f.minimum !== null ? `, ${cell(f.minimum)} to ${cell(f.maximum)}` : ""}
                </div>
                {f.bins.length > 0 && (
                  <div className="hist" role="img" aria-label={`histogram of ${f.name}`}>
                    {f.bins.map((b, i) => (
                      <span key={i} style={{ height: `${(100 * b) / Math.max(...f.bins)}%` }} title={String(b)} />
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        {p && (p.missing ?? []).length > 0 && (
          <div className="note err">
            × No output for {p.missing!.length === 1 ? "input" : "inputs"} {p.missing!.slice(0, 8).map((m) => `ik ${m.ik}`).join(", ")}
            {p.missing!.length > 8 ? " …" : ""}: activations{" "}
            {p.missing!.slice(0, 8).map((m) => (
              <Link key={m.taskid} to={`${base}/a/${m.taskid}`} style={{ marginRight: 6 }}>
                #{m.taskid}
              </Link>
            ))}
            ended with an error.
          </div>
        )}
        {!p ? (
          <Loading />
        ) : p.rows.length === 0 ? (
          <Empty>No tuples{applied ? " match the filter" : ""}.</Empty>
        ) : (
          <div className="tw">
            <table className="t">
              <thead>
                <tr>
                  {p.columns.map((c) => (
                    <th key={c} className="r">
                      {c}
                    </th>
                  ))}
                  <th>{output ? "written by" : "read by"}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {p.rows.map((row, i) => (
                  <tr key={i} className={lineageKey === row[keyColumn] ? "sel" : ""}>
                    {row.map((v, j) => (
                      <td key={j} className="r">
                        {cell(v)}
                      </td>
                    ))}
                    <td>{p.activations[i] !== null ? <Link to={`${base}/a/${p.activations[i]}`}>#{p.activations[i]}</Link> : "–"}</td>
                    <td>
                      <button type="button" className="btn link" onClick={() => setLineageKey(Number(row[keyColumn]))}>
                        where from?
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {p && (
          <div className="toolbar">
            <span className="sub">
              Rows {p.total ? offset + 1 : 0} to {Math.min(offset + PAGE, p.total)} of {p.total}
            </span>
            <button type="button" className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
              Previous
            </button>
            <button type="button" className="btn small" disabled={offset + PAGE >= p.total} onClick={() => setOffset(offset + PAGE)}>
              Next
            </button>
          </div>
        )}
      </Card>
      {lineageKey !== null && <Lineage name={name} tupleKey={lineageKey} onClose={() => setLineageKey(null)} />}
    </>
  );
}

export function Lineage({ name, tupleKey, onClose, wid: w, eid: e }: { name: string; tupleKey: number; onClose?: () => void; wid?: string; eid?: number }) {
  const context = useOutletContext<ExecutionContext | undefined>();
  const wid = w ?? context!.wid;
  const eid = e ?? context!.eid;
  const steps = useGet<LineageStep[]>(paths.lineage(wid, eid, name, tupleKey));
  const base = `/w/${encodeURIComponent(wid)}/e/${eid}`;
  return (
    <Card
      title={`Where ${name} ${tupleKey} comes from`}
      sub="Each tuple, the activation that wrote it, and the tuples that activation read, back to the input files (ekeyspace)."
      actions={onClose && (
        <button type="button" className="btn small" onClick={onClose}>
          Close
        </button>
      )}
    >
      <Problem error={steps.error} />
      {!steps.data ? (
        <Loading />
      ) : steps.data.length === 0 ? (
        <Empty>No such tuple in this execution.</Empty>
      ) : (
        <div className="lineage">
          {steps.data.map((s, i) => (
            <div key={i} className="step">
              <div className="toolbar">
                <b className="mono">{s.relation}</b>
                <span className="sub">
                  {s.kind === "Output" ? "written by" : "read by"} {s.activity}
                </span>
                {s.taskid !== null && <Link to={`${base}/a/${s.taskid}`}>#{s.taskid}</Link>}
                {s.status && <StatePill state={s.status} />}
              </div>
              <div className="tw">
                <table className="t">
                  <thead>
                    <tr>
                      {s.columns.map((c) => (
                        <th key={c} className="r">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {s.rows.map((r, j) => (
                      <tr key={j}>
                        {r.map((v, k) => (
                          <td key={k} className="r">
                            {cell(v)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
