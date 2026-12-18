// The workflow as the editor changes it. Every function returns a new workflow (for undo).
import type { ActivityIn, FieldIn, WorkflowIn } from "../api";

export type Operator = ActivityIn["operator"];
export const OPERATORS: Operator[] = ["MAP", "SPLIT_MAP", "REDUCE", "FILTER", "MR_QUERY", "SR_QUERY"];
export const MODELS: WorkflowIn["exec_model"][] = ["DYN_FAF", "STA_FAF", "DYN_FTF", "STA_FTF"];

export const OPERATOR_HELP: Record<Operator, string> = {
  MAP: "One activation per input tuple, one output tuple each.",
  SPLIT_MAP: "One activation per input tuple; it may write many output tuples.",
  REDUCE: "One activation per group of input tuples with the same operand values.",
  FILTER: "One activation per input tuple; it keeps the tuple or drops it.",
  MR_QUERY: "No activations: SQL over the workflow's relations, run in the database; its result is the output relation.",
  SR_QUERY: "No activations: SQL over the workflow's relations, run in the database; its result is the output relation.",
};

export function newWorkflow(tag = "workflow"): WorkflowIn {
  return {
    tag,
    description: "",
    exec_tag: `${tag}-1`,
    exec_model: "DYN_FAF",
    max_failure: 1,
    user_interaction: false,
    redundancy: false,
    reliability: null,
    cores: null,
    input_files: { IAct1: "input.dataset" },
    activities: [
      {
        tag: "act1",
        operator: "MAP",
        description: "",
        activation: "",
        template: null,
        extractor: null,
        operands: [],
        input_relation: "IAct1",
        output_relation: "OAct1",
        dependency: null,
        fields: [
          { name: "ID", type: "float", input: true, output: true, decimal_places: 0, operation: null },
        ],
      },
    ],
  };
}

function unique(base: string, taken: Set<string>): string {
  if (!taken.has(base.toLowerCase())) return base;
  for (let n = 2; ; n++) if (!taken.has(`${base}${n}`.toLowerCase())) return `${base}${n}`;
}

export function relationNames(w: WorkflowIn): Set<string> {
  return new Set(w.activities.flatMap((a) => [a.input_relation.toLowerCase(), a.output_relation.toLowerCase()]));
}

/** A new activity; with ``after``, it reads that activity's output. */
export function addActivity(w: WorkflowIn, operator: Operator, after?: string): [WorkflowIn, string] {
  const tags = new Set(w.activities.map((a) => a.tag.toLowerCase()));
  const tag = unique(`act${w.activities.length + 1}`, tags);
  const names = relationNames(w);
  const suffix = tag.charAt(0).toUpperCase() + tag.slice(1);
  const input = unique(`I${suffix}`, names);
  const output = unique(`O${suffix}`, new Set([...names, input.toLowerCase()]));
  let activity: ActivityIn = {
    tag,
    operator,
    description: "",
    activation: "",
    template: null,
    extractor: null,
    operands: [],
    input_relation: input,
    output_relation: output,
    dependency: null,
    fields: [],
  };
  let next: WorkflowIn = { ...w, activities: [...w.activities, activity] };
  if (after && w.activities.some((a) => a.tag === after)) {
    next = setDependency(next, tag, after);
    activity = next.activities.find((a) => a.tag === tag)!;
    activity = { ...activity, fields: activity.fields.map((f) => ({ ...f, output: true })) };
    next = replaceActivity(next, tag, activity);
  } else {
    next = { ...next, input_files: { ...next.input_files, [input]: `${input.toLowerCase()}.dataset` } };
    next = replaceActivity(next, tag, { ...activity, fields: [{ name: "ID", type: "float", input: true, output: true, decimal_places: 0, operation: null }] });
  }
  return [next, tag];
}

export function replaceActivity(w: WorkflowIn, tag: string, activity: ActivityIn): WorkflowIn {
  let next: WorkflowIn = { ...w, activities: w.activities.map((a) => (a.tag === tag ? activity : a)) };
  if (activity.tag !== tag) {
    next = { ...next, activities: next.activities.map((a) => (a.dependency === tag ? { ...a, dependency: activity.tag } : a)) };
  }
  const old = w.activities.find((a) => a.tag === tag);
  if (old && !activity.dependency && old.input_relation !== activity.input_relation && old.input_relation in next.input_files) {
    const files = { ...next.input_files };
    files[activity.input_relation] = files[old.input_relation];
    delete files[old.input_relation];
    next = { ...next, input_files: files };
  }
  return next;
}

export function removeActivity(w: WorkflowIn, tag: string): WorkflowIn {
  const gone = w.activities.find((a) => a.tag === tag);
  let next: WorkflowIn = { ...w, activities: w.activities.filter((a) => a.tag !== tag) };
  for (const a of next.activities.filter((x) => x.dependency === tag)) next = setDependency(next, a.tag, null);
  if (gone && !gone.dependency) {
    const files = { ...next.input_files };
    delete files[gone.input_relation];
    next = { ...next, input_files: files };
  }
  return next;
}

/** Make ``tag`` read the output of ``upstream`` (or a file again, with null). */
export function setDependency(w: WorkflowIn, tag: string, upstream: string | null): WorkflowIn {
  const activity = w.activities.find((a) => a.tag === tag);
  if (!activity) return w;
  if (upstream !== null && (upstream === tag || reaches(w, tag, upstream))) return w; // no cycles
  const files = { ...w.input_files };
  let fields = activity.fields;
  if (upstream === null) {
    if (!(activity.input_relation in files)) files[activity.input_relation] = `${activity.input_relation.toLowerCase()}.dataset`;
  } else {
    delete files[activity.input_relation];
    const source = w.activities.find((a) => a.tag === upstream)!;
    // the reader gives a dependent input the fields of the output it reads
    const inherited = source.fields.filter((f) => f.output);
    const names = new Set(inherited.map((f) => f.name.toLowerCase()));
    fields = [
      ...inherited.map((f) => {
        const own = activity.fields.find((x) => x.name.toLowerCase() === f.name.toLowerCase());
        return { ...f, input: true, output: own?.output ?? false, operation: own?.operation ?? null };
      }),
      ...activity.fields.filter((f) => !names.has(f.name.toLowerCase())).map((f) => ({ ...f, input: false })).filter((f) => f.output),
    ];
  }
  return { ...replaceActivity(w, tag, { ...activity, dependency: upstream, fields }), input_files: files };
}

/** Whether ``from`` is upstream of ``to`` through dependencies. */
export function reaches(w: WorkflowIn, from: string, to: string): boolean {
  let current: string | null | undefined = to;
  const seen = new Set<string>();
  while (current && !seen.has(current)) {
    if (current === from) return true;
    seen.add(current);
    current = w.activities.find((a) => a.tag === current)?.dependency;
  }
  return false;
}

export function placeholders(activity: ActivityIn): string[] {
  return [...activity.fields.filter((f) => f.input).map((f) => f.name), "WFDIR"];
}

export function setField(activity: ActivityIn, index: number, field: FieldIn): ActivityIn {
  return { ...activity, fields: activity.fields.map((f, i) => (i === index ? field : f)) };
}

/** Rows for the graph, top to bottom: an activity sits one row below the activity it reads. */
export function layout(w: WorkflowIn): Map<string, { x: number; y: number }> {
  const depth = new Map<string, number>();
  const depthOf = (tag: string, guard = 0): number => {
    if (depth.has(tag)) return depth.get(tag)!;
    const a = w.activities.find((x) => x.tag === tag);
    const d = a?.dependency && guard < 50 ? depthOf(a.dependency, guard + 1) + 1 : 0;
    depth.set(tag, d);
    return d;
  };
  const rows = new Map<number, number>();
  const result = new Map<string, { x: number; y: number }>();
  for (const a of w.activities) {
    const d = depthOf(a.tag);
    const row = rows.get(d) ?? 0;
    rows.set(d, row + 1);
    result.set(a.tag, { x: row * 250, y: 80 + d * 170 });
  }
  return result;
}

/** Problems the editor can see before asking the server. */
export function problems(w: WorkflowIn): string[] {
  const found: string[] = [];
  const tags = new Map<string, number>();
  for (const a of w.activities) tags.set(a.tag.toLowerCase(), (tags.get(a.tag.toLowerCase()) ?? 0) + 1);
  for (const [tag, n] of tags) if (n > 1) found.push(`two activities are tagged ${tag}`);
  for (const a of w.activities) {
    if (!a.activation.trim()) found.push(`${a.tag}: the command (activation) is empty`);
    if (!a.fields.some((f) => f.input)) found.push(`${a.tag}: the input relation has no fields`);
    if (!a.fields.some((f) => f.output)) found.push(`${a.tag}: the output relation has no fields`);
    if (!a.dependency && !w.input_files[a.input_relation]) found.push(`${a.tag}: no file for input relation ${a.input_relation}`);
    if (a.operator === "REDUCE" && !(a.operands ?? []).length) found.push(`${a.tag}: REDUCE needs fields to group by`);
  }
  return found;
}
