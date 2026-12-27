// @vitest-environment happy-dom
import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { fixtures } from "./fixtures";
import { amountText, JournalScreen } from "./screens/JournalScreen";
import { JournalResponse } from "./types";

it.each([
  [1, "nápoje", "1 nápoj"],
  [2, "nápoje", "2 nápoje"],
  [5, "nápoje", "5 nápojů"],
  [1.5, "nápoje", "1,5 nápoje"],
  [1, "šálky", "1 šálek"],
])("counts %s %s in Czech", (amount, unit, text) => {
  expect(amountText(amount, unit)).toBe(text);
});

describe("JournalScreen interactive writing", () => {
  const root = document.createElement("div");
  beforeEach(() => {
    document.body.appendChild(root);
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    render(null, root);
    root.remove();
    vi.restoreAllMocks();
  });

  const baseJournal: JournalResponse = {
    ...fixtures.journal,
    can_write: true,
    log_date: "2026-10-24",
    min_log_date: "2026-10-11",
    max_log_date: "2026-10-25",
    entries: [
      {
        behavior: "sauna",
        name: "Sauna",
        amount: null,
        note: null,
        active: true,
      },
      {
        behavior: "alcohol",
        name: "Alkohol",
        amount: 2.0,
        note: null,
        active: true,
      },
    ],
  };

  it("renders interactive chips with aria-pressed and stepper when can_write is true", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Check hint text
    expect(root.textContent).toContain(
      "Klepnutím zapíšeš včerejší večer. Jiné věci (třeba „kafe v 15:00“) napiš koučovi v Claude."
    );

    // Alcohol is active and has unit -> shows stepper buttons
    const alcoholBtn = root.querySelector('button[aria-pressed="true"]') as HTMLButtonElement;
    expect(alcoholBtn).not.toBeNull();

    const decBtn = root.querySelector('button[aria-label="Snížit Alkohol"]') as HTMLButtonElement;
    const incBtn = root.querySelector('button[aria-label="Zvýšit Alkohol"]') as HTMLButtonElement;
    expect(decBtn).not.toBeNull();
    expect(incBtn).not.toBeNull();
    expect(root.textContent).toContain("2 nápoje");
  });

  it("toggling an inactive chip calls PUT and activates it", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    const apiSendSpy = vi
      .spyOn(api, "apiSend")
      .mockImplementation(async (_method, _url, body: any) => ({
        data: {
          ...baseJournal,
          entries: [
            ...baseJournal.entries,
            {
              behavior: body.behavior,
              name: "Jídlo < 2 h před spaním",
              amount: body.amount,
              note: body.note,
              active: true,
            },
          ],
        },
        error: null,
        asOf: null,
        isOffline: false,
        sessionExpired: false,
      }));

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Find late_meal chip (inactive)
    const lateMealBtn = Array.from(root.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Jídlo < 2 h")
    );
    expect(lateMealBtn).not.toBeNull();
    expect(lateMealBtn?.getAttribute("aria-pressed")).toBe("false");

    await act(async () => {
      lateMealBtn?.click();
    });

    expect(apiSendSpy).toHaveBeenCalledWith("PUT", "/api/journal/entries", {
      date: "2026-10-24",
      behavior: "late_meal",
      amount: null,
      note: null,
    });
    const updatedBtn = Array.from(root.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Jídlo < 2 h")
    );
    expect(updatedBtn?.getAttribute("aria-pressed")).toBe("true");
  });

  it("toggling an active chip calls DELETE and deactivates it", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    const apiSendSpy = vi.spyOn(api, "apiSend").mockResolvedValue({
      data: { deleted: true },
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    const saunaBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Sauna"
    );
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("true");

    await act(async () => {
      saunaBtn?.click();
    });

    expect(apiSendSpy).toHaveBeenCalledWith(
      "DELETE",
      "/api/journal/entries?date=2026-10-24&behavior=sauna"
    );
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("false");
  });

  it("stepper updates amount and debounces PUT call", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    const apiSendSpy = vi.spyOn(api, "apiSend").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    const incBtn = root.querySelector('button[aria-label="Zvýšit Alkohol"]') as HTMLButtonElement;
    expect(root.textContent).toContain("2 nápoje");

    await act(async () => {
      incBtn.click();
    });
    // Immediately updated in UI
    expect(root.textContent).toContain("3 nápoje");
    expect(apiSendSpy).not.toHaveBeenCalled();

    // Fast-forward debounce
    await act(async () => {
      vi.advanceTimersByTime(650);
    });

    expect(apiSendSpy).toHaveBeenCalledWith("PUT", "/api/journal/entries", {
      date: "2026-10-24",
      behavior: "alcohol",
      amount: 3,
      note: null,
    });
  });

  it("a failed save returns the stepper to the saved amount, not to the last tap", async () => {
    const answer = { error: null, asOf: null, isOffline: false, sessionExpired: false };
    vi.spyOn(api, "apiFetch").mockResolvedValue({ ...answer, data: baseJournal });
    vi.spyOn(api, "apiSend").mockResolvedValue({ ...answer, data: null, error: "x" });
    await act(async () => render(<JournalScreen date="2026-10-25" />, root));
    await act(async () => Promise.resolve());

    for (const shown of ["3 nápoje", "4 nápoje"]) {
      const more = root.querySelector('button[aria-label="Zvýšit Alkohol"]') as HTMLButtonElement;
      await act(async () => more.click());
      expect(root.textContent).toContain(shown);
    }
    await act(async () => {
      vi.advanceTimersByTime(650);
    });
    expect(root.textContent).toContain("2 nápoje");
    expect(root.textContent).toContain("Nepodařilo se uložit");
  });

  it("saves a pending stepper change when the app goes to the background", async () => {
    const answer = { error: null, asOf: null, isOffline: false, sessionExpired: false };
    vi.spyOn(api, "apiFetch").mockResolvedValue({ ...answer, data: baseJournal });
    const send = vi.spyOn(api, "apiSend").mockResolvedValue({ ...answer, data: baseJournal });
    await act(async () => render(<JournalScreen date="2026-10-25" />, root));
    await act(async () => Promise.resolve());

    const more = root.querySelector('button[aria-label="Zvýšit Alkohol"]') as HTMLButtonElement;
    await act(async () => more.click());
    expect(send).not.toHaveBeenCalled();
    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    hidden.mockRestore();
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("loads the entries again on return after a long absence", async () => {
    const answer = { error: null, asOf: null, isOffline: false, sessionExpired: false };
    const load = vi.spyOn(api, "apiFetch").mockResolvedValue({ ...answer, data: baseJournal });
    await act(async () => render(<JournalScreen date="2026-10-25" />, root));
    await act(async () => Promise.resolve());

    const now = Date.now();
    const clock = vi.spyOn(Date, "now");
    for (const [minutes, loads] of [[5, 1], [11, 2]]) {
      clock.mockReturnValue(now + minutes * 60_000);
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      expect(load).toHaveBeenCalledTimes(loads);
    }
    clock.mockRestore();
    expect(load.mock.lastCall?.[0]).toContain(`log_date=${baseJournal.log_date}`);
  });

  it("rolls back and shows Czech error line on failure", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    vi.spyOn(api, "apiSend").mockResolvedValue({
      data: null,
      error: "Nepodařilo se uložit, zkus to znovu",
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    const saunaBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Sauna"
    );
    await act(async () => {
      saunaBtn?.click();
    });

    // Rollback: sauna should still be active, error line displayed
    expect(root.textContent).toContain("Nepodařilo se uložit, zkus to znovu");
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("true");
  });

  it("renders read-only view when can_write is false", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: { ...baseJournal, can_write: false },
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // No stepper buttons, no button chips
    const incBtn = root.querySelector('button[aria-label="Zvýšit Alkohol"]');
    expect(incBtn).toBeNull();
    const pressedButtons = root.querySelectorAll('button[aria-pressed]');
    expect(pressedButtons.length).toBe(0);
  });

  it("+ then toggle off quickly ends inactive", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    const apiSendSpy = vi.spyOn(api, "apiSend").mockResolvedValue({
      data: { deleted: true },
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    const incBtn = root.querySelector('button[aria-label="Zvýšit Alkohol"]') as HTMLButtonElement;
    expect(incBtn).not.toBeNull();

    const alcoholToggleBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Alkohol"
    );
    expect(alcoholToggleBtn).not.toBeNull();

    // 1. Step +
    await act(async () => {
      incBtn.click();
    });
    // 2. Quickly toggle off before debounce fires
    await act(async () => {
      alcoholToggleBtn?.click();
    });

    // Advance any remaining timers
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });

    // Stepper PUT was cancelled; only DELETE was dispatched
    expect(apiSendSpy).toHaveBeenCalledWith(
      "DELETE",
      "/api/journal/entries?date=2026-10-24&behavior=alcohol"
    );
    expect(apiSendSpy).not.toHaveBeenCalledWith(
      "PUT",
      "/api/journal/entries",
      expect.objectContaining({ behavior: "alcohol" })
    );

    // Alcohol chip ends up inactive
    const finalAlcoholBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Alkohol"
    );
    expect(finalAlcoholBtn?.getAttribute("aria-pressed")).toBe("false");
  });

  it("failure of one behaviour does not undo another", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    vi.spyOn(api, "apiSend").mockImplementation(async (method, path) => {
      if (method === "DELETE" && path.includes("behavior=sauna")) {
        return {
          data: { deleted: true },
          error: null,
          asOf: null,
          isOffline: false,
          sessionExpired: false,
        };
      }
      if (method === "DELETE" && path.includes("behavior=alcohol")) {
        return {
          data: null,
          error: "Nepodařilo se uložit, zkus to znovu",
          asOf: null,
          isOffline: false,
          sessionExpired: false,
        };
      }
      return {
        data: null,
        error: "Unknown",
        asOf: null,
        isOffline: false,
        sessionExpired: false,
      };
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Toggle off sauna (succeeds)
    const saunaBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Sauna"
    );
    await act(async () => {
      saunaBtn?.click();
    });
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("false");

    // Toggle off alcohol (fails)
    const alcoholBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Alkohol"
    );
    await act(async () => {
      alcoholBtn?.click();
    });

    // Alcohol should roll back to active
    expect(root.textContent).toContain("Nepodařilo se uložit, zkus to znovu");
    const alcoholAfterRollback = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Alkohol"
    );
    expect(alcoholAfterRollback).not.toBeNull();
    // Stepper still visible for alcohol
    expect(root.querySelector('button[aria-label="Zvýšit Alkohol"]')).not.toBeNull();

    // Sauna is STILL inactive and was NOT undone!
    const saunaAfter = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Sauna"
    );
    expect(saunaAfter?.getAttribute("aria-pressed")).toBe("false");
  });

  it("DELETE that returns 404 counts as success in UI", async () => {
    vi.spyOn(api, "apiFetch").mockResolvedValue({
      data: baseJournal,
      error: null,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });
    vi.spyOn(api, "apiSend").mockResolvedValue({
      data: null,
      error: "Nepodařilo se uložit, zkus to znovu",
      status: 404,
      asOf: null,
      isOffline: false,
      sessionExpired: false,
    });

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await act(async () => {
      await Promise.resolve();
    });

    const saunaBtn = Array.from(root.querySelectorAll("button")).find(
      (b) => b.textContent === "Sauna"
    );
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("true");

    await act(async () => {
      saunaBtn?.click();
    });

    // 404 treated as success: no error line, sauna marked inactive
    expect(root.textContent).not.toContain("Nepodařilo se uložit, zkus to znovu");
    expect(saunaBtn?.getAttribute("aria-pressed")).toBe("false");
  });
});

describe("JournalScreen day switching", () => {
  const root = document.createElement("div");
  beforeEach(() => {
    document.body.appendChild(root);
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    render(null, root);
    root.remove();
    vi.restoreAllMocks();
  });

  const day24: JournalResponse = {
    ...fixtures.journal,
    can_write: true,
    log_date: "2026-10-24",
    min_log_date: "2026-10-11",
    max_log_date: "2026-10-25",
    entries: [{ behavior: "alcohol", name: "Alkohol", amount: 2, note: null, active: true }],
  };
  const day23: JournalResponse = { ...day24, log_date: "2026-10-23", entries: [] };

  const ok = <T,>(data: T) => ({
    data,
    error: null,
    asOf: null,
    isOffline: false,
    sessionExpired: false,
  });

  // Serves the evening the URL asks for; without log_date, yesterday's.
  const serveDays = (...days: JournalResponse[]) =>
    vi.spyOn(api, "apiFetch").mockImplementation(async (path: string) => {
      const asked = new URLSearchParams(path.split("?")[1]).get("log_date") ?? days[0].log_date;
      const day = days.find((d) => d.log_date === asked);
      return day ? ok(day) : { ...ok(null), error: "Not found" };
    });

  const settle = async () => {
    await act(async () => {
      await Promise.resolve();
    });
  };
  const button = (label: string) =>
    root.querySelector(`button[aria-label="${label}"]`) as HTMLButtonElement;
  const chip = (name: string) =>
    Array.from(root.querySelectorAll("button")).find((b) => b.textContent === name);

  it("goes to the previous evening and logs there", async () => {
    const fetchSpy = serveDays(day24, day23);
    const sendSpy = vi.spyOn(api, "apiSend").mockResolvedValue(ok({ ...day23, entries: [] }));

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();
    expect(root.textContent).toContain("Včera, so 24. 10.");

    await act(async () => {
      button("Předchozí den").click();
    });
    await settle();

    expect(fetchSpy).toHaveBeenLastCalledWith("/api/journal?days=60&log_date=2026-10-23");
    expect(root.textContent).toContain("Pá 23. 10.");
    expect(root.textContent).toContain("Klepnutím zapíšeš večer pá 23. 10. Jiné věci");
    expect(button("Zvýšit Alkohol")).toBeNull();

    await act(async () => {
      chip("Sauna")?.click();
    });
    expect(sendSpy).toHaveBeenCalledWith("PUT", "/api/journal/entries", {
      date: "2026-10-23",
      behavior: "sauna",
      amount: null,
      note: null,
    });
  });

  it("stops at today and at the oldest day of the window", async () => {
    serveDays({ ...day24, log_date: "2026-10-25" });
    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();
    expect(root.textContent).toContain("Dnes, ne 25. 10.");
    expect(root.textContent).toContain("Klepnutím zapíšeš dnešní večer.");
    expect(button("Další den").disabled).toBe(true);
    expect(button("Předchozí den").disabled).toBe(false);

    render(null, root);
    vi.restoreAllMocks();
    serveDays({ ...day24, log_date: "2026-10-11" });
    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();
    expect(button("Předchozí den").disabled).toBe(true);
    expect(button("Další den").disabled).toBe(false);
  });

  it("saves a pending stepper change for its own evening when switching", async () => {
    serveDays(day24, day23);
    let finishPut: (value: ReturnType<typeof ok<JournalResponse>>) => void = () => {};
    const sendSpy = vi.spyOn(api, "apiSend").mockImplementation(
      () => new Promise((resolve) => (finishPut = resolve))
    );

    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();

    await act(async () => {
      button("Zvýšit Alkohol").click();
    });
    await act(async () => {
      button("Předchozí den").click();
    });
    await settle();

    // Sent at once, for the 24th, without waiting for the debounce
    expect(sendSpy).toHaveBeenCalledWith("PUT", "/api/journal/entries", {
      date: "2026-10-24",
      behavior: "alcohol",
      amount: 3,
      note: null,
    });
    expect(root.textContent).toContain("Pá 23. 10.");

    // The reply for the 24th does not replace the 23rd on screen
    await act(async () => {
      finishPut(ok({ ...day24, entries: [{ ...day24.entries[0], amount: 3 }] }));
    });
    await settle();
    expect(root.textContent).toContain("Pá 23. 10.");
    expect(button("Zvýšit Alkohol")).toBeNull();
  });

  it("keeps the shown evening when the other day fails to load", async () => {
    serveDays(day24);
    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();

    await act(async () => {
      button("Předchozí den").click();
    });
    await settle();

    expect(root.textContent).toContain("Včera, so 24. 10.");
    expect(chip("Alkohol")?.disabled).toBe(false);
  });

  it("saves a pending stepper change when leaving the screen", async () => {
    serveDays(day24);
    const sendSpy = vi.spyOn(api, "apiSend").mockResolvedValue(ok(day24));
    await act(async () => {
      render(<JournalScreen date="2026-10-25" />, root);
    });
    await settle();

    await act(async () => {
      button("Zvýšit Alkohol").click();
    });
    await act(async () => {
      render(null, root);
    });

    expect(sendSpy).toHaveBeenCalledWith("PUT", "/api/journal/entries", {
      date: "2026-10-24",
      behavior: "alcohol",
      amount: 3,
      note: null,
    });
  });
});
