// Colors follow the activity, in the workflow's order, never the rank in a chart.
// The categorical slots and the status red are a validated palette (colorblind-safe in order).
export const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
export const FAILED = "#dc3c3d";
export const GOOD = "#0aac23";
export const NEUTRAL = "#9AA3B0";

export function activityColors(tags: string[]): Map<string, string> {
  // more activities than slots share the neutral color; their names stay on every mark
  return new Map(tags.map((tag, i) => [tag, SERIES[i] ?? NEUTRAL]));
}
