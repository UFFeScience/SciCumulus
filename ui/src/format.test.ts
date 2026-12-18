import { describe, expect, it } from "vitest";
import { ago, bytes, cell, csv, mean, percent, percentile, seconds, stdev } from "./format";

describe("format", () => {
  it("shows durations at a precision that suits them", () => {
    expect(seconds(null)).toBe("–");
    expect(seconds(0.456)).toBe("0.46 s");
    expect(seconds(13.42)).toBe("13.4 s");
    expect(seconds(125)).toBe("2 min 5 s");
    expect(seconds(3 * 3600 + 600)).toBe("3 h 10 min");
  });

  it("writes whole floats without a decimal part", () => {
    expect(cell(40)).toBe("40");
    expect(cell(0.1 + 0.2)).toBe("0.3");
    expect(cell(null)).toBe("");
    expect(cell("a;b")).toBe("a;b");
  });

  it("quotes CSV cells that need it", () => {
    expect(csv(["id", "text"], [[1, 'say "hi"'], [2, "a;b"], [3, "plain"]])).toBe('id,text\n1,"say ""hi"""\n2,"a;b"\n3,plain\n');
  });

  it("computes percentiles, means and sample standard deviations", () => {
    expect(percentile([], 50)).toBeNull();
    expect(percentile([1, 2, 3, 4], 50)).toBe(2.5);
    expect(percentile([10, 20], 90)).toBe(19);
    expect(mean([2, 4, 6])).toBe(4);
    expect(stdev([2, 4, 6])).toBe(2);
    expect(stdev([5])).toBeNull();
  });

  it("formats counts of things", () => {
    expect(percent(1, 3)).toBe("33%");
    expect(percent(1, 0)).toBe("–");
    expect(bytes(2048)).toBe("2.0 KB");
    expect(ago("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:05:00Z"))).toBe("5 min ago");
  });
});
