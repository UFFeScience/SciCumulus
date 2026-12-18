import { xml as xmlLanguage } from "@codemirror/lang-xml";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import CodeMirror from "@uiw/react-codemirror";
import { Background, Controls, Handle, Position, ReactFlow, type Connection, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { paths, post, put, useGet, type ActivityIn, type FieldIn, type Info, type SpecCheck, type WorkflowDetail, type WorkflowIn, type WorkflowSummary } from "../api";
import { activityColors } from "../colors";
import { Card, Code, Empty, Loading, Problem } from "../components/ui";
import {
  addActivity,
  layout,
  MODELS,
  newWorkflow,
  OPERATOR_HELP,
  OPERATORS,
  placeholders,
  problems,
  removeActivity,
  replaceActivity,
  setDependency,
  setField,
  type Operator,
} from "../editor/model";

export function EditorPicker() {
  const [params] = useSearchParams();
  const workflows = useGet<WorkflowSummary[]>(paths.workflows);
  if (params.get("new")) return <Editor wid={null} />;
  return (
    <Card title="Edit a workflow" sub="Pick a SciCumulus.xml, or start a new one.">
      <Problem error={workflows.error} />
      {!workflows.data ? (
        <Loading />
      ) : (
        <div className="tw">
          <table className="t">
            <tbody>
              {workflows.data.filter((w) => !w.error).map((w) => (
                <tr key={w.id}>
                  <th>
                    <Link to={`/editor/${encodeURIComponent(w.id)}`}>{w.tag}</Link>
                  </th>
                  <td className="mono">{w.file}</td>
                  <td>{w.activities.map((a) => a.operator).join(" → ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div>
        <Link className="btn" to="/editor?new=1">
          New workflow
        </Link>
      </div>
    </Card>
  );
}

export function EditorPage() {
  const { wid = "" } = useParams();
  return <Editor key={wid} wid={wid} />;
}

function Editor({ wid }: { wid: string | null }) {
  const detail = useGet<WorkflowDetail>(wid ? paths.workflow(wid) : null, { staleTime: Infinity });
  if (wid && detail.error) return <Problem error={detail.error} />;
  if (wid && !detail.data) return <Loading what="Loading the workflow" />;
  if (detail.data && !detail.data.editable) {
    return (
      <Card title={detail.data.summary.tag ?? wid}>
        <div className="note warn">{detail.data.not_editable}</div>
        <Code light>{detail.data.xml}</Code>
      </Card>
    );
  }
  return <EditorBody wid={wid} detail={detail.data ?? null} initial={detail.data?.editable ?? newWorkflow()} />;
}

type Selection = { kind: "workflow" } | { kind: "activity"; tag: string };

function EditorBody({ wid, detail, initial }: { wid: string | null; detail: WorkflowDetail | null; initial: WorkflowIn }) {
  const [history, setHistory] = useState<WorkflowIn[]>([initial]);
  const workflow = history[history.length - 1];
  const [selection, setSelection] = useState<Selection>({ kind: workflow.activities.length ? "activity" : "workflow", tag: workflow.activities[0]?.tag } as Selection);
  const [check, setCheck] = useState<SpecCheck | null>(null);
  const [folder, setFolder] = useState("");
  const info = useGet<Info>(paths.info);
  const client = useQueryClient();
  const navigate = useNavigate();
  const changed = history.length > 1;
  const local = problems(workflow);

  const update = (next: WorkflowIn) => setHistory((h) => [...h.slice(-49), next]);
  const undo = () => setHistory((h) => (h.length > 1 ? h.slice(0, -1) : h));

  // ask the server whether the file it would write reads back, half a second after a change
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(async () => {
      try {
        setCheck(
          wid
            ? await post<SpecCheck>(paths.check(wid), workflow)
            : await post<SpecCheck>(paths.checkNew, { folder: folder || "new_workflow", workflow }),
        );
      } catch (e) {
        setCheck({ ok: false, errors: [String((e as Error).message)], warnings: [], xml: "" });
      }
    }, 500);
    return () => window.clearTimeout(timer.current);
  }, [workflow, wid, folder]);

  const save = useMutation({
    mutationFn: () => (wid ? put<WorkflowDetail>(paths.workflow(wid), workflow) : post<WorkflowDetail>(paths.workflows, { folder, workflow })),
    onSuccess: (saved) => {
      client.invalidateQueries();
      setHistory([saved.editable ?? workflow]);
      if (!wid) navigate(`/editor/${encodeURIComponent(saved.summary.id)}`);
    },
  });

  const selected = selection.kind === "activity" ? workflow.activities.find((a) => a.tag === selection.tag) : undefined;

  return (
    <>
      <div className="xh">
        <div className="crumb">
          <Link to="/editor">Editor</Link> / {detail?.summary.file ?? "new workflow"}
        </div>
        <div className="xrow">
          <h1>{workflow.tag}</h1>
          {changed ? <span className="pill p-warn">Unsaved changes</span> : <span className="pill p-ok">Saved</span>}
          <span className="sub mono">{detail?.summary.file}</span>
          <div className="acts">
            <button type="button" className="btn" onClick={() => setSelection({ kind: "workflow" })}>
              Workflow settings
            </button>
            <button type="button" className="btn" onClick={undo} disabled={!changed}>
              Undo
            </button>
            {!wid && <input className="in" placeholder="new folder, e.g. my_workflow" value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="Folder" />}
            <button
              type="button"
              className="btn primary"
              disabled={!info.data?.runs_allowed || save.isPending || (wid !== null && !changed) || (check !== null && !check.ok) || (!wid && !folder)}
              onClick={() => save.mutate()}
              title={info.data?.runs_allowed ? undefined : "The interface was started with --read-only"}
            >
              Save SciCumulus.xml
            </button>
            {wid && (
              <Link className="btn" to={`/?run=${encodeURIComponent(wid)}`}>
                Run
              </Link>
            )}
          </div>
        </div>
        <Problem error={save.error} />
        {check?.warnings.map((w) => (
          <div key={w} className="note warn">
            {w}
          </div>
        ))}
        {save.isSuccess && !changed && <div className="note ok">Saved{wid ? "; the previous file is kept as SciCumulus.xml.bak" : ""}.</div>}
      </div>
      <Card>
        <div className="toolbar">
          <span className="fl">Add activity</span>
          {OPERATORS.map((op) => (
            <button
              key={op}
              type="button"
              className="btn small mono"
              title={OPERATOR_HELP[op]}
              onClick={() => {
                const [next, tag] = addActivity(workflow, op, selected?.tag ?? workflow.activities.at(-1)?.tag);
                update(next);
                setSelection({ kind: "activity", tag });
              }}
            >
              {op}
            </button>
          ))}
          <span className="sub">A new activity reads the output of the selected one; drag between boxes to change what reads what.</span>
        </div>
      </Card>
      <div className="split">
        <Card title="Graph" sub="Select a box to edit it. Arrows are the relations between activities.">
          <Graph workflow={workflow} selected={selection.kind === "activity" ? selection.tag : null} onSelect={(tag) => setSelection(tag ? { kind: "activity", tag } : { kind: "workflow" })} onChange={update} />
        </Card>
        <div className="side" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {selected ? (
            <ActivityPanel
              key={selected.tag}
              workflow={workflow}
              activity={selected}
              onChange={(a) => {
                update(replaceActivity(workflow, selected.tag, a));
                if (a.tag !== selected.tag) setSelection({ kind: "activity", tag: a.tag });
              }}
              onDependency={(upstream) => update(setDependency(workflow, selected.tag, upstream))}
              onFile={(file) => update({ ...workflow, input_files: { ...workflow.input_files, [selected.input_relation]: file } })}
              onRemove={() => {
                update(removeActivity(workflow, selected.tag));
                setSelection({ kind: "workflow" });
              }}
            />
          ) : (
            <WorkflowPanel workflow={workflow} onChange={update} />
          )}
        </div>
      </div>
      <div className="row">
        <Card title="Checks" sub="The file is read back as scicumulus run would read it.">
          {local.map((p) => (
            <div key={p} className="note warn">
              {p}
            </div>
          ))}
          {check === null ? (
            <Loading what="Checking" />
          ) : check.ok ? (
            <div className="note ok">Reads back without errors.</div>
          ) : (
            check.errors.map((e) => (
              <div key={e} className="note err">
                × {e}
              </div>
            ))
          )}
        </Card>
        <Card title="SciCumulus.xml" sub="What saving writes, in the original format (passwords hidden here).">
          {check?.xml ? <CodeMirror value={check.xml} editable={false} extensions={[xmlLanguage()]} basicSetup={{ lineNumbers: true, foldGutter: false }} maxHeight="420px" /> : <Empty>Nothing to show yet.</Empty>}
        </Card>
      </div>
    </>
  );
}

type ActivityNode = Node<{ activity: ActivityIn; color: string; selected: boolean }, "activity">;
type RelationNode = Node<{ name: string; file?: string; final?: boolean }, "relation">;

function ActivityBox({ data }: NodeProps<ActivityNode>) {
  const a = data.activity;
  return (
    <div className={`rf-node${data.selected ? " sel" : ""}`} style={{ borderTop: `3px solid ${data.color}` }}>
      <Handle type="target" position={Position.Top} />
      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
        <b>{a.tag}</b>
        <span className="op">{a.operator}</span>
      </div>
      <div className="cmd" title={a.activation}>
        {a.activation || <i>no command yet</i>}
      </div>
      <div className="sub" style={{ fontSize: 11 }}>
        in: {a.fields.filter((f) => f.input).map((f) => f.name).join(" ") || "–"}
        <br />
        out: {a.fields.filter((f) => f.output).map((f) => f.name).join(" ") || "–"}
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}

function RelationBox({ data }: NodeProps<RelationNode>) {
  return (
    <div className="rf-node rel">
      {data.final && <Handle type="target" position={Position.Top} />}
      <b className="mono">{data.name}</b>
      <div className="sub" style={{ fontSize: 11 }}>
        {data.final ? "final output" : `input relation, file ${data.file}`}
      </div>
      {!data.final && <Handle type="source" position={Position.Bottom} />}
    </div>
  );
}

const nodeTypes = { activity: ActivityBox, relation: RelationBox };

function Graph({ workflow, selected, onSelect, onChange }: { workflow: WorkflowIn; selected: string | null; onSelect: (tag: string | null) => void; onChange: (w: WorkflowIn) => void }) {
  const colors = activityColors(workflow.activities.map((a) => a.tag));
  const positions = useMemo(() => layout(workflow), [workflow]);
  const read = new Set(workflow.activities.map((a) => a.dependency).filter(Boolean));
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  for (const a of workflow.activities) {
    const p = positions.get(a.tag)!;
    nodes.push({ id: `a:${a.tag}`, type: "activity", position: p, data: { activity: a, color: colors.get(a.tag)!, selected: a.tag === selected } });
    if (a.dependency) {
      edges.push({ id: `d:${a.tag}`, source: `a:${a.dependency}`, target: `a:${a.tag}`, label: a.input_relation, deletable: true, animated: false });
    } else {
      nodes.push({ id: `r:${a.tag}`, type: "relation", position: { x: p.x + 20, y: p.y - 72 }, data: { name: a.input_relation, file: workflow.input_files[a.input_relation] ?? "?" }, selectable: false });
      edges.push({ id: `i:${a.tag}`, source: `r:${a.tag}`, target: `a:${a.tag}`, deletable: false });
    }
    if (!read.has(a.tag)) {
      nodes.push({ id: `o:${a.tag}`, type: "relation", position: { x: p.x + 20, y: p.y + 108 }, data: { name: a.output_relation, final: true }, selectable: false });
      edges.push({ id: `f:${a.tag}`, source: `a:${a.tag}`, target: `o:${a.tag}`, deletable: false });
    }
  }
  const connect = (c: Connection) => {
    if (c.source?.startsWith("a:") && c.target?.startsWith("a:")) onChange(setDependency(workflow, c.target.slice(2), c.source.slice(2)));
  };
  return (
    <div className="graph">
      <ReactFlow
        key={workflow.activities.map((a) => `${a.tag}<${a.dependency ?? ""}`).join(",")}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onConnect={connect}
        onNodeClick={(_, node) => node.id.startsWith("a:") && onSelect(node.id.slice(2))}
        onPaneClick={() => onSelect(null)}
        onEdgesDelete={(gone) => {
          let next = workflow;
          for (const e of gone) if (e.id.startsWith("d:")) next = setDependency(next, e.id.slice(2), null);
          if (next !== workflow) onChange(next);
        }}
        nodesDraggable={false}
        zoomOnScroll={false}
        preventScrolling={false}
        fitView
        fitViewOptions={{ padding: 0.2, maxZoom: 1.1 }}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={16} color="#E1E5EB" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

function ActivityPanel({
  workflow,
  activity,
  onChange,
  onDependency,
  onFile,
  onRemove,
}: {
  workflow: WorkflowIn;
  activity: ActivityIn;
  onChange: (a: ActivityIn) => void;
  onDependency: (upstream: string | null) => void;
  onFile: (file: string) => void;
  onRemove: () => void;
}) {
  const [tag, setTag] = useState(activity.tag);
  const command = useRef<HTMLTextAreaElement>(null);
  const set = (patch: Partial<ActivityIn>) => onChange({ ...activity, ...patch });
  const insert = (name: string) => {
    const text = `%=${name}%`;
    const box = command.current;
    const at = box ? box.selectionStart : activity.activation.length;
    set({ activation: activity.activation.slice(0, at) + text + activity.activation.slice(box ? box.selectionEnd : at) });
  };
  const others = workflow.activities.filter((a) => a.tag !== activity.tag);
  const query = activity.operator === "MR_QUERY" || activity.operator === "SR_QUERY";
  return (
    <Card title={`Activity ${activity.tag}`} sub={OPERATOR_HELP[activity.operator as Operator]} actions={<button type="button" className="btn small danger" onClick={onRemove}>Remove</button>}>
      <div className="form" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <label className="field">
          <span className="fl">Activity</span>
          <input className="in" value={tag} onChange={(e) => setTag(e.target.value)} onBlur={() => tag && tag !== activity.tag && set({ tag })} />
        </label>
        <label className="field">
          <span className="fl">Operator</span>
          <select className="in" value={activity.operator} onChange={(e) => set({ operator: e.target.value as Operator })}>
            {OPERATORS.map((op) => (
              <option key={op}>{op}</option>
            ))}
          </select>
        </label>
      </div>
      <label className="field">
        <span className="fl">{query ? "SQL (activation)" : "Command (activation)"}</span>
        <textarea ref={command} className="in" value={activity.activation} onChange={(e) => set({ activation: e.target.value })} rows={3} />
        <span className="toolbar">
          <span className="hint">Insert</span>
          {(query ? [...placeholders(activity), "KEY", "EWKFID"] : placeholders(activity)).map((p) => (
            <button key={p} type="button" className="btn small mono" onClick={() => insert(p)}>
              %={p}%
            </button>
          ))}
        </span>
      </label>
      {!query && (
        <label className="field">
          <span className="fl">Template folder, copied into each workspace</span>
          <input className="in mono" value={activity.template ?? ""} placeholder="none" onChange={(e) => set({ template: e.target.value || null })} />
        </label>
      )}
      <div className="form" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <label className="field">
          <span className="fl">Input</span>
          <select className="in" value={activity.dependency ?? ""} onChange={(e) => onDependency(e.target.value || null)}>
            <option value="">a file</option>
            {others.map((a) => (
              <option key={a.tag} value={a.tag}>
                output of {a.tag}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="fl">Input relation</span>
          <input className="in mono" value={activity.input_relation} onChange={(e) => set({ input_relation: e.target.value })} />
        </label>
      </div>
      {!activity.dependency && (
        <label className="field">
          <span className="fl">File of {activity.input_relation}</span>
          <input
            className="in mono"
            value={workflow.input_files[activity.input_relation] ?? ""}
            onChange={(e) => onFile(e.target.value)}
          />
          <span className="hint">In the experiment folder, ';'-separated with a header line.</span>
        </label>
      )}
      <label className="field">
        <span className="fl">Output relation</span>
        <input className="in mono" value={activity.output_relation} onChange={(e) => set({ output_relation: e.target.value })} />
      </label>
      {activity.operator === "REDUCE" && (
        <label className="field">
          <span className="fl">Group by (operand)</span>
          <input className="in mono" value={(activity.operands ?? []).join(",")} placeholder="T1" onChange={(e) => set({ operands: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} />
        </label>
      )}
      {!query && (
        <label className="field">
          <span className="fl">Extractor</span>
          <input className="in mono" value={activity.extractor ?? ""} placeholder="none: read ERelation.txt" onChange={(e) => set({ extractor: e.target.value || null })} />
        </label>
      )}
      <Fields activity={activity} onChange={onChange} />
    </Card>
  );
}

function Fields({ activity, onChange }: { activity: ActivityIn; onChange: (a: ActivityIn) => void }) {
  const update = (i: number, patch: Partial<FieldIn>) => onChange(setField(activity, i, { ...activity.fields[i], ...patch }));
  return (
    <div className="field">
      <span className="fl">Fields</span>
      <div className="tw">
        <table className="t">
          <thead>
            <tr>
              <th>Field</th>
              <th>Type</th>
              <th>In</th>
              <th>Out</th>
              <th>Dec.</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {activity.fields.map((f, i) => (
              <tr key={i}>
                <td>
                  <input className="in small mono" style={{ width: 80 }} value={f.name} onChange={(e) => update(i, { name: e.target.value })} aria-label="Field name" />
                </td>
                <td>
                  <select className="in small" value={f.type} onChange={(e) => update(i, { type: e.target.value as FieldIn["type"] })} aria-label="Type">
                    <option>float</option>
                    <option>string</option>
                    <option>file</option>
                  </select>
                </td>
                <td>
                  <input type="checkbox" checked={f.input ?? false} disabled={Boolean(activity.dependency) && (f.input ?? false)} onChange={(e) => update(i, { input: e.target.checked })} aria-label="Input" />
                </td>
                <td>
                  <input type="checkbox" checked={f.output ?? false} onChange={(e) => update(i, { output: e.target.checked })} aria-label="Output" />
                </td>
                <td>
                  <input className="in small" type="number" min={0} style={{ width: 50 }} value={f.decimal_places ?? ""} onChange={(e) => update(i, { decimal_places: e.target.value === "" ? null : Number(e.target.value) })} aria-label="Decimal places" />
                </td>
                <td>
                  <button type="button" className="btn link" onClick={() => onChange({ ...activity, fields: activity.fields.filter((_, j) => j !== i) })} aria-label={`Remove ${f.name}`}>
                    ×
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div>
        <button
          type="button"
          className="btn small"
          onClick={() => onChange({ ...activity, fields: [...activity.fields, { name: `F${activity.fields.length + 1}`, type: "float", input: !activity.dependency, output: true, decimal_places: 0, operation: null }] })}
        >
          Add field
        </button>
      </div>
    </div>
  );
}

function WorkflowPanel({ workflow, onChange }: { workflow: WorkflowIn; onChange: (w: WorkflowIn) => void }) {
  const set = (patch: Partial<WorkflowIn>) => onChange({ ...workflow, ...patch });
  return (
    <Card title="Workflow settings" sub="The conceptual workflow's tag and the execution settings.">
      <div className="form" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <label className="field">
          <span className="fl">Workflow tag</span>
          <input className="in" value={workflow.tag} onChange={(e) => set({ tag: e.target.value })} />
        </label>
        <label className="field">
          <span className="fl">Execution tag</span>
          <input className="in" value={workflow.exec_tag} onChange={(e) => set({ exec_tag: e.target.value })} />
        </label>
        <label className="field">
          <span className="fl">Model</span>
          <select className="in" value={workflow.exec_model} onChange={(e) => set({ exec_model: e.target.value as WorkflowIn["exec_model"] })}>
            {MODELS.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
          <span className="hint">DYN: activations are handed out as slots free up. FTF pipelines MAP → MAP.</span>
        </label>
        <label className="field">
          <span className="fl">max_failure</span>
          <input className="in" type="number" min={1} value={workflow.max_failure} onChange={(e) => set({ max_failure: Math.max(1, Number(e.target.value)) })} />
          <span className="hint">Attempts per activation.</span>
        </label>
        <label className="field">
          <span className="fl">Reliability</span>
          <input className="in" type="number" min={0} max={1} step={0.05} value={workflow.reliability ?? ""} placeholder="off" onChange={(e) => set({ reliability: e.target.value === "" ? null : Number(e.target.value) })} />
          <span className="hint">Stop handing work to a worker whose failure rate goes above it.</span>
        </label>
        <label className="field">
          <span className="fl">Cores</span>
          <input className="in" type="number" min={1} value={workflow.cores ?? ""} placeholder="one per CPU" onChange={(e) => set({ cores: e.target.value === "" ? null : Number(e.target.value) })} />
        </label>
      </div>
      <label className="check">
        <input type="checkbox" checked={workflow.redundancy} onChange={(e) => set({ redundancy: e.target.checked })} />
        Redundancy: copy slow attempts (mean + 2.33 sd) to another slot
      </label>
      <label className="check">
        <input type="checkbox" checked={workflow.user_interaction} onChange={(e) => set({ user_interaction: e.target.checked })} />
        User interaction
      </label>
      <label className="field">
        <span className="fl">Description</span>
        <input className="in" value={workflow.description} onChange={(e) => set({ description: e.target.value })} />
      </label>
    </Card>
  );
}
