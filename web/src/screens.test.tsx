// @vitest-environment happy-dom
/**
 * Render every screen with the real API samples from fixtures/api/ (written by
 * tests/test_web.py) and fail on any exception, so a screen cannot silently die on the
 * shape of the data again.
 */
import { ComponentChild, render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fixtures } from "./fixtures";
import { ActivityScreen } from "./screens/ActivityScreen";
import { CalendarScreen } from "./screens/CalendarScreen";
import { HealthspanScreen } from "./screens/HealthspanScreen";
import { JournalScreen } from "./screens/JournalScreen";
import { MainScreen } from "./screens/MainScreen";
import { NightScreen } from "./screens/NightScreen";
import { NutritionScreen } from "./screens/NutritionScreen";
import { RecoveryScreen } from "./screens/RecoveryScreen";
import { ReportScreen } from "./screens/ReportScreen";
import { SleepScreen } from "./screens/SleepScreen";
import { StrainScreen } from "./screens/StrainScreen";
import { TrendsScreen } from "./screens/TrendsScreen";

const apiState = vi.hoisted(() => ({ loadFailed: false, sessionExpired: false }));

vi.mock("./api", () => ({
  apiState,
  apiFetch: async (path: string) => {
    if (apiState.loadFailed) return { data: null, error: "Chyba sítě", isOffline: true };
    const name = path.replace(/^\/api\//, "").split("?")[0] as keyof typeof fixtures;
    return { data: fixtures[name], error: null, asOf: null, isOffline: false, sessionExpired: false };
  },
  apiSend: async () => ({
    data: null,
    error: null,
    asOf: null,
    isOffline: false,
    sessionExpired: false,
  }),
}));

const DATE = "2026-10-25";
// SVG attributes whose real names are camelCase.
const SVG_CAMEL_CASE = new Set(["viewBox", "preserveAspectRatio"]);
const noop = () => {};

const screens: [string, ComponentChild, string][] = [
  ["Dnes", <MainScreen date={DATE} onDateChange={noop} />, "Co ovlivnilo recovery"],
  ["Recovery", <RecoveryScreen date={DATE} />, "Z čeho se skóre skládá"],
  ["Spánek", <SleepScreen date={DATE} onDateChange={noop} />, "Fáze spánku"],
  ["Strain", <StrainScreen date={DATE} onDateChange={noop} />, "Čas v zónách"],
  ["Jídlo", <NutritionScreen date={DATE} onDateChange={noop} />, "Ovesná kaše"],
  ["Trendy", <TrendsScreen date={DATE} />, "7denní průměr"],
  ["Kalendář", <CalendarScreen date={DATE} onDayOpen={noop} />, "posilování"],
  ["Deník", <JournalScreen date={DATE} />, "Alkohol"],
  ["Přehled", <ReportScreen date={DATE} />, "Hrudník"],
  ["Healthspan", <HealthspanScreen />, "BIOLOGICKÝ VĚK"],
  ["Aktivita", <ActivityScreen date={DATE} />, "Aktivní minuty"],
  ["Noc", <NightScreen date={DATE} />, "SpO₂"],
];

describe("screens render the API fixtures", () => {
  const root = document.createElement("div");
  document.body.appendChild(root);
  afterEach(() => render(null, root));

  it.each(screens)("%s", async (_name, screen, expected) => {
    const errors: unknown[] = [];
    const onError = vi.spyOn(console, "error").mockImplementation((...args) => errors.push(args));
    await act(async () => {
      render(screen, root);
    });
    // Let the screen's fetch resolve and re-render with the data.
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    onError.mockRestore();
    expect(errors).toEqual([]);
    expect(root.textContent).toContain(expected);
    // Preact passes attribute names through as written: strokeWidth would be an
    // unknown attribute and the ring or line would fall back to a 1 px stroke.
    const camelCase = [...root.querySelectorAll("svg, svg *")].flatMap((el) =>
      el.getAttributeNames().filter((name) => /[A-Z]/.test(name) && !SVG_CAMEL_CASE.has(name)),
    );
    expect(camelCase).toEqual([]);
  });

  it("shows both kinds of cardio with one effect", async () => {
    await act(async () => render(<HealthspanScreen />, root));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(root.textContent).toMatch(
      /zónách 1–3210 min\/týden · cíl ≥ 150 min.*zónách 4–522 min\/týden · cíl ≥ 75 min.*dohromady/,
    );
    expect(root.textContent?.match(/−2,6 r\./g)).toHaveLength(1);
  });

  it("shows goals, also one that cannot be evaluated", async () => {
    await act(async () => {
      render(<ReportScreen date={DATE} />, root);
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(root.textContent).toContain("Váha 84 kg");
    expect(root.textContent).toContain("Dosavadním tempem v termínu");
    expect(root.textContent).toMatch(/Dřep 140 kg.*cíl 140Zatím bez vyhodnocení/);
  });

  it.each(screens)("%s does not say there is no data when loading failed", async (_name, screen) => {
    apiState.loadFailed = true;
    await act(async () => render(screen, root));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    apiState.loadFailed = false;
    expect(root.textContent).toContain("Data se nepodařilo načíst");
    expect(root.textContent).not.toMatch(/zatím/i);
  });

  it("counts the strain left to the recommended range as it is shown", async () => {
    const original = fixtures.day;
    const scores = { ...original.scores, strain: 11, strain_target_low: 7.8, strain_target_high: 10.8 };
    fixtures.day = { ...original, scores } as typeof original;
    await act(async () => render(<MainScreen date={DATE} onDateChange={noop} />, root));
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    fixtures.day = original;
    expect(root.textContent).toContain("8–11");
    expect(root.textContent).toContain("Cíl splněn");
  });

  it("does not make up a calorie target when none is set", async () => {
    const original = fixtures.nutrition;
    fixtures.nutrition = { ...original, target_kcal: null } as unknown as typeof original;
    await act(async () => {
      render(<NutritionScreen date={DATE} onDateChange={noop} />, root);
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    fixtures.nutrition = original;
    expect(root.textContent).toContain("bez cíle kalorií");
    expect(root.textContent).not.toMatch(/2\s?400|zbývá|cíl kcal/);
  });
});
