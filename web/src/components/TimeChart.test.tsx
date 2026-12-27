// @vitest-environment happy-dom
import { render } from "preact";
import { describe, expect, it } from "vitest";
import { TimeChart } from "./TimeChart";

function xLabels(count: number): { text: string; anchor: string | null }[] {
  const points = Array.from({ length: count }, (_, i) => ({
    date: `2026-10-${String(i + 1).padStart(2, "0")}`,
    values: [50 + i],
  }));
  const root = document.createElement("div");
  render(
    <TimeChart points={points} series={[{ label: "HRV", color: "#fff", unit: "ms" }]} xAxis yAxis />,
    root,
  );
  return Array.from(root.querySelectorAll("text"))
    .filter((t) => t.textContent?.includes("10."))
    .map((t) => ({ text: t.textContent ?? "", anchor: t.getAttribute("text-anchor") }));
}

it("tells close ticks apart", () => {
  const root = document.createElement("div");
  const points = [81.8, 81.95].map((v, i) => ({ date: `2026-10-0${i + 1}`, values: [v] }));
  render(<TimeChart points={points} series={[{ label: "váha", color: "#fff", unit: "kg" }]} yAxis />, root);
  const labels = Array.from(root.querySelectorAll("text")).map((t) => t.textContent);
  expect(new Set(labels).size).toBe(labels.length);
});

it("does not make up an axis when there is no value", () => {
  const root = document.createElement("div");
  const points = [{ date: "2026-10-01", values: [null] }];
  render(<TimeChart points={points} series={[{ label: "HRV", color: "#fff", unit: "ms" }]} yAxis />, root);
  expect(root.textContent).toBe("Zatím žádná data");
});

describe("TimeChart x axis", () => {
  it("aligns the outer date labels inward so they are not clipped", () => {
    expect(xLabels(30)).toEqual([
      { text: "1. 10.", anchor: "start" },
      { text: "10. 10.", anchor: "middle" },
      { text: "20. 10.", anchor: "middle" },
      { text: "30. 10.", anchor: "end" },
    ]);
  });

  it("centres a single label", () => {
    expect(xLabels(1)).toEqual([{ text: "1. 10.", anchor: "middle" }]);
  });
});
