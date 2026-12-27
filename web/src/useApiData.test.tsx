// @vitest-environment happy-dom
import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { useApiData } from "./useApiData";

const root = document.createElement("div");
let answers: Record<string, (data: string | null, isOffline?: boolean) => Promise<void>>;
let refresh: () => void;

function Screen({ path }: { path: string }) {
  const state = useApiData<string>(path);
  refresh = state.refresh;
  return <p>{state.data ?? (state.loading ? "skeleton" : "empty")}</p>;
}
const show = (path: string) => act(async () => render(<Screen path={path} />, root));

beforeEach(() => {
  vi.useFakeTimers();
  answers = {};
  vi.spyOn(api, "apiFetch").mockImplementation(
    (path) =>
      new Promise((resolve) => {
        answers[path] = (data, isOffline = false) =>
          act(async () =>
            resolve({ data, error: null, asOf: null, isOffline, sessionExpired: false } as never)
          );
      })
  );
});
afterEach(() => {
  render(null, root);
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("ignores a day that answers after a later one was picked", async () => {
  await show("23");
  await show("22");
  await answers["22"]("numbers of 22");
  await answers["23"]("numbers of 23");
  expect(root.textContent).toBe("numbers of 22");
});

it("does not keep the previous day when the picked one fails or is slow", async () => {
  await show("23");
  await answers["23"]("numbers of 23");
  await show("22");
  expect(root.textContent).toBe("numbers of 23");
  await act(async () => {
    vi.advanceTimersByTime(400);
  });
  expect(root.textContent).toBe("skeleton");
  await answers["22"](null);
  expect(root.textContent).toBe("empty");
});

it("keeps the numbers when only their refresh fails", async () => {
  await show("23");
  await answers["23"]("numbers of 23");
  await act(async () => {
    refresh();
  });
  await answers["23"](null);
  expect(root.textContent).toBe("numbers of 23");
});

it("does not take another day's numbers for its own when refreshed while loading", async () => {
  await show("23");
  await answers["23"]("numbers of 23");
  await show("22");
  await act(async () => {
    refresh();
  });
  await answers["22"](null);
  expect(root.textContent).toBe("empty");
});

it("loads old numbers again on return, however short each absence was", async () => {
  await show("23");
  await answers["23"]("numbers of 23");
  const fetched = vi.mocked(api.apiFetch);
  fetched.mockClear();
  for (const calls of [0, 1]) {
    vi.advanceTimersByTime(6 * 60_000);
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(fetched).toHaveBeenCalledTimes(calls);
  }
  expect(root.textContent).toBe("numbers of 23");
});

it("replaces saved numbers once the phone is online again", async () => {
  await show("23");
  await answers["23"]("saved in the morning", true);
  await act(async () => {
    window.dispatchEvent(new Event("online"));
  });
  await answers["23"]("numbers of 23");
  expect(root.textContent).toBe("numbers of 23");
});
