// @vitest-environment happy-dom
import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { App } from "./App";

describe("returning to an app left open", () => {
  const root = document.createElement("div");
  const answer = { data: null, error: null, asOf: null, isOffline: false, sessionExpired: false };
  let fetched: ReturnType<typeof vi.spyOn>;

  const leaveAndReturn = async (at: string) => {
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    vi.setSystemTime(new Date(at));
    state.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    state.mockRestore();
  };
  const open = async (url: string) => {
    window.history.replaceState({}, "", url);
    await act(async () => render(<App />, root));
    fetched.mockClear();
  };

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-24T22:00:00") });
    fetched = vi.spyOn(api, "apiFetch").mockResolvedValue(answer);
    document.body.appendChild(root);
  });
  afterEach(() => {
    render(null, root);
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("moves to the new day in the morning", async () => {
    await open("/?date=2026-10-24");
    await leaveAndReturn("2026-10-25T07:00:00");
    expect(window.location.search).toBe("");
    expect(fetched).toHaveBeenCalledWith(expect.stringContaining("2026-10-25"));
  });

  it("moves to the new day after an evening that ran past midnight", async () => {
    await open("/?date=2026-10-24");
    await leaveAndReturn("2026-10-25T00:10:00");
    await leaveAndReturn("2026-10-25T07:00:00");
    expect(window.location.search).toBe("");
    expect(fetched).toHaveBeenLastCalledWith(expect.stringContaining("2026-10-25"));
  });

  it("stays on an older day the user picked", async () => {
    await open("/?date=2026-10-20");
    await leaveAndReturn("2026-10-25T07:00:00");
    expect(window.location.search).toBe("?date=2026-10-20");
  });
});
