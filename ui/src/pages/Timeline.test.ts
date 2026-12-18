import { describe, expect, it } from "vitest";
import type { Attempt } from "../api";
import { SLOW_SIGMAS, slowThresholds } from "./Timeline";

function attempt(taskid: number, took: number, outcome = "succeeded"): Attempt {
  const started = Date.parse("2026-01-01T00:00:00Z");
  return {
    taskid,
    attempt: 1,
    activity: "act1",
    outcome,
    started: new Date(started).toISOString(),
    ended: new Date(started + took * 1000).toISOString(),
    worker: "local",
    machine: "m",
    slot: 0,
    exit_status: outcome === "succeeded" ? 0 : 1,
    error: null,
  };
}

describe("slow attempts", () => {
  it("are the finished ones slower than the mean plus 2.33 standard deviations", () => {
    expect(SLOW_SIGMAS).toBe(2.33);
    const attempts = [...Array.from({ length: 20 }, (_, i) => attempt(i, 1 + (i % 2) * 0.1)), attempt(99, 10), attempt(100, 50, "failed")];
    const [act1] = slowThresholds(attempts, ["act1"]);
    expect(act1.n).toBe(21);
    expect(act1.slower.map((a) => a.taskid)).toEqual([99]);
    expect(act1.threshold).toBeGreaterThan(act1.mean!);
  });
});
