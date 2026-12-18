import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatePill } from "./ui";

describe("StatePill", () => {
  it("never tells a state by color alone", () => {
    const { container } = render(
      <>
        <StatePill state="finished_with_errors" />
        <StatePill state="FINISHED" />
        <StatePill state="something new" />
      </>,
    );
    expect(screen.getByText("Finished with errors")).toBeInTheDocument();
    expect(screen.getByText("Finished")).toBeInTheDocument();
    expect(screen.getByText("something new")).toBeInTheDocument();
    // failures also carry a cross
    expect(container.querySelector(".p-err")?.textContent).toBe("×Finished with errors");
  });
});
