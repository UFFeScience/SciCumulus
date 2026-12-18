import * as Plot from "@observablehq/plot";
import { useEffect, useRef, useState } from "react";

/** An Observable Plot chart that takes the width of its container and redraws when it changes.
 *  ``onPick`` gets the datum under the pointer (from a pointer-transformed mark) when the chart is clicked. */
export function PlotChart({ make, label, onPick }: { make: (width: number) => Plot.PlotOptions; label: string; onPick?: (value: unknown) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = box.current;
    if (!element || width <= 0) return;
    const chart = Plot.plot({
      style: { fontFamily: "inherit", fontSize: "11px", color: "#5B6472", overflow: "visible" },
      ...make(width),
      width,
    });
    chart.setAttribute("role", "img");
    chart.setAttribute("aria-label", label);
    const pick = () => onPick?.((chart as unknown as { value?: unknown }).value ?? null);
    if (onPick) {
      chart.addEventListener("click", pick);
      chart.style.cursor = "pointer";
    }
    element.replaceChildren(chart);
    return () => {
      chart.removeEventListener("click", pick);
      chart.remove();
    };
  }, [make, width, label, onPick]);

  return <div className="plot" ref={box} />;
}
