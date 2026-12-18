import { describe, expect, it } from "vitest";
import type { WorkflowIn } from "../api";
import { addActivity, layout, newWorkflow, problems, reaches, removeActivity, replaceActivity, setDependency } from "./model";

function twoActivities(): WorkflowIn {
  let w = newWorkflow("wf");
  w = replaceActivity(w, "act1", {
    ...w.activities[0],
    activation: "echo %=ID%",
    fields: [
      { name: "ID", type: "float", input: true, output: true, decimal_places: 0, operation: null },
      { name: "T1", type: "float", input: true, output: false, decimal_places: 0, operation: null },
      { name: "T2", type: "float", input: true, output: true, decimal_places: 0, operation: null },
    ],
  });
  const [next] = addActivity(w, "MAP", "act1");
  return replaceActivity(next, "act2", { ...next.activities[1], activation: "echo %=T2%" });
}

describe("the editor's workflow model", () => {
  it("adds an activity that reads the output of the selected one", () => {
    const w = twoActivities();
    const act2 = w.activities[1];
    expect(act2.tag).toBe("act2");
    expect(act2.dependency).toBe("act1");
    // a dependent input has the fields of the output it reads, and no file
    expect(act2.fields.filter((f) => f.input).map((f) => f.name)).toEqual(["ID", "T2"]);
    expect(Object.keys(w.input_files)).toEqual(["IAct1"]);
    expect(problems(w)).toEqual([]);
  });

  it("gives a new first activity its own input file", () => {
    const [w, tag] = addActivity(newWorkflow(), "SPLIT_MAP");
    const added = w.activities.find((a) => a.tag === tag)!;
    expect(added.dependency).toBeNull();
    expect(w.input_files[added.input_relation]).toBe(`${added.input_relation.toLowerCase()}.dataset`);
  });

  it("refuses a dependency that would make a cycle", () => {
    const w = twoActivities();
    expect(reaches(w, "act1", "act2")).toBe(true);
    expect(setDependency(w, "act1", "act2")).toBe(w);
    expect(setDependency(w, "act1", "act1")).toBe(w);
  });

  it("renaming an activity renames the dependencies on it", () => {
    const w = twoActivities();
    const renamed = replaceActivity(w, "act1", { ...w.activities[0], tag: "first" });
    expect(renamed.activities[1].dependency).toBe("first");
  });

  it("removing an activity makes the ones that read it read a file again", () => {
    const w = removeActivity(twoActivities(), "act1");
    expect(w.activities.map((a) => a.tag)).toEqual(["act2"]);
    expect(w.activities[0].dependency).toBeNull();
    expect(w.input_files[w.activities[0].input_relation]).toBeDefined();
    expect(w.input_files.IAct1).toBeUndefined();
  });

  it("names what the server would refuse", () => {
    let w = twoActivities();
    w = replaceActivity(w, "act2", { ...w.activities[1], operator: "REDUCE", activation: "" });
    expect(problems(w)).toEqual(["act2: the command (activation) is empty", "act2: REDUCE needs fields to group by"]);
  });

  it("lays activities out one row below the activity they read", () => {
    const [w] = addActivity(twoActivities(), "FILTER", "act1");
    const at = layout(w);
    expect(at.get("act1")!.y).toBeLessThan(at.get("act2")!.y);
    expect(at.get("act2")!.y).toBe(at.get("act3")!.y);
    expect(at.get("act2")!.x).not.toBe(at.get("act3")!.x);
  });
});
