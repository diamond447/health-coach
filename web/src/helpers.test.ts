import { describe, expect, it } from "vitest";
import {
  addDays,
  calculateBand,
  findNearestIndex,
  foodColor,
  formatDateCzech,
  formatDateRangeCzech,
  formatDecimal,
  formatDuration,
  formatDurationShort,
  formatFactorEffect,
  formatFactorValue,
  formatNumber,
  formatQuarterChange,
  formatSyncTime,
  formatTime,
  getTodayString,
  isToday,
  mapValueToY,
  niceTicks,
  pointX,
  recoveryColor,
  recoveryZoneLabel,
  ringDash,
  seriesPoints,
  sleepColor,
  strainColor,
} from "./helpers";

describe("formatNumber", () => {
  it("formats numbers with Czech thousand separators", () => {
    expect(formatNumber(8432)).toBe("8 432");
    expect(formatNumber(0)).toBe("0");
    expect(formatNumber(100)).toBe("100");
    expect(formatNumber(1000000)).toBe("1 000 000");
  });

  it("handles null/undefined/NaN", () => {
    expect(formatNumber(null)).toBe("–");
    expect(formatNumber(undefined)).toBe("–");
    expect(formatNumber(NaN)).toBe("–");
  });
});

describe("formatDecimal", () => {
  it("formats decimal with comma", () => {
    expect(formatDecimal(11.8, 1)).toBe("11,8");
    expect(formatDecimal(-0.4, 1)).toBe("−0,4");
    expect(formatDecimal(0, 1)).toBe("0,0");
  });

  it("shows sign when requested", () => {
    expect(formatDecimal(0.4, 1, true)).toBe("+0,4");
    expect(formatDecimal(-0.4, 1, true)).toBe("−0,4");
    expect(formatDecimal(0, 1, true)).toBe("0,0");
  });

  it("handles null/undefined/NaN", () => {
    expect(formatDecimal(null)).toBe("–");
    expect(formatDecimal(undefined)).toBe("–");
  });
});

describe("formatDuration", () => {
  it("formats minutes into hours and minutes", () => {
    expect(formatDuration(432)).toBe("7 h 12 min");
    expect(formatDuration(46)).toBe("46 min");
    expect(formatDuration(60)).toBe("1 h 00 min");
    expect(formatDuration(0)).toBe("0 min");
  });

  it("handles short duration formatting", () => {
    expect(formatDurationShort(432)).toBe("7 h 12");
    expect(formatDurationShort(46)).toBe("0 h 46");
  });

  it("handles null/negative", () => {
    expect(formatDuration(null)).toBe("–");
    expect(formatDuration(-10)).toBe("–");
  });
});

describe("formatDateCzech", () => {
  it("formats YYYY-MM-DD into Czech short format", () => {
    expect(formatDateCzech("2026-10-25")).toBe("ne 25. 10.");
    expect(formatDateCzech("2026-10-26")).toBe("po 26. 10.");
  });

  it("handles addDays and isToday", () => {
    expect(addDays("2026-10-25", 1)).toBe("2026-10-26");
    expect(addDays("2026-10-25", -1)).toBe("2026-10-24");
    expect(isToday(getTodayString())).toBe(true);
    expect(isToday("1999-01-01")).toBe(false);
  });
});

describe("formatSyncTime", () => {
  it("names the day unless it is today", () => {
    const now = new Date("2026-12-24T09:00:00+01:00");
    expect(formatSyncTime("2026-12-24T08:44:00+01:00", now)).toBe("v 08:44");
    expect(formatSyncTime("2026-12-23T23:50:00+01:00", now)).toBe("včera v 23:50");
    expect(formatSyncTime("2026-12-22T08:44:00+01:00", now)).toBe("22. 12. v 08:44");
  });
});

describe("formatTime", () => {
  it("extracts HH:MM", () => {
    expect(formatTime("2026-10-25T14:30:00+01:00")).toBe("14:30");
    expect(formatTime("08:15:22")).toBe("08:15");
    expect(formatTime(null)).toBe("–");
  });
});

describe("chart geometry", () => {
  it("calculates ring stroke-dasharray", () => {
    // radius 40: circ = 2 * PI * 40 = 251.327...
    const dash = ringDash(50, 100, 40);
    const [len, circ] = dash.split(" ").map(Number);
    expect(len).toBeCloseTo(125.7, 0);
    expect(circ).toBeCloseTo(251.3, 0);
  });

  it("computes polyline series points", () => {
    const { points } = seriesPoints([10, 20, 30], 100, 50, 10, 30, 0);
    // x values: 0, 50, 100. y values for min/max: 10 -> 50, 20 -> 25, 30 -> 0.
    expect(points).toBe("0.0,50.0 50.0,25.0 100.0,0.0");
  });

  it("calculates band y and height", () => {
    const { y, h } = calculateBand(20, 40, 100, 0, 50, 0);
    // maxVal=50, minVal=0, height=100.
    // y(40) = ((50 - 40) / 50) * 100 = 20
    // y(20) = ((50 - 20) / 50) * 100 = 60
    // h = 60 - 20 = 40
    expect(y).toBe(20);
    expect(h).toBe(40);
  });
});

describe("zone colors", () => {
  it("returns correct recovery color and zone label", () => {
    expect(recoveryColor(75)).toBe("#2BD47D");
    expect(recoveryZoneLabel(75)).toBe("ZELENÁ");
    expect(recoveryColor(50)).toBe("#F5C542");
    expect(recoveryZoneLabel(50)).toBe("ŽLUTÁ");
    expect(recoveryColor(25)).toBe("#FF5A5F");
    expect(recoveryZoneLabel(25)).toBe("ČERVENÁ");
    expect(recoveryColor(null)).toBe("#5C636D");
    expect(recoveryZoneLabel(null)).toBe("");
  });

  it("returns other colors", () => {
    expect(strainColor()).toBe("#3D9BFF");
    expect(foodColor()).toBe("#FFB15C");
    expect(sleepColor(90)).toBe("#9C8CFF");
    expect(sleepColor(70)).toBe("#5D5499");
  });
});

describe("healthspan helpers", () => {
  it("tells a clear change over a quarter from noise", () => {
    expect(formatQuarterChange({ years: -1.2, clear: true })).toBe("−1,2 roku");
    expect(formatQuarterChange({ years: 0.9, clear: true })).toBe("+0,9 roku");
    expect(formatQuarterChange({ years: -0.4, clear: false })).toBe("bez jasné změny");
    expect(formatQuarterChange(null)).toBe("—");
  });

  it("formats factor effect with color", () => {
    expect(formatFactorEffect(-0.6)).toEqual({ text: "−0,6 r.", color: "#7DB8FF" });
    expect(formatFactorEffect(0.2)).toEqual({ text: "+0,2 r.", color: "#FFB15C" });
    expect(formatFactorEffect(0.0)).toEqual({ text: "0,0 r.", color: "#9BA3AF" });
    expect(formatFactorEffect(null)).toEqual({ text: "—", color: "#9BA3AF" });
  });

  it("formats factor values", () => {
    expect(formatFactorValue("sleep_regularity", 78, "%")).toBe("78 %");
    expect(formatFactorValue("sleep_duration", 7.066, "h")).toBe("7 h 04");
    expect(formatFactorValue("moderate_activity", 210, "min/týden")).toBe("210 min/týden");
    expect(formatFactorValue("steps", 8900, "/den")).toBe("8 900/den");
    expect(formatFactorValue("vo2max", null, "ml/kg/min")).toBe("zatím bez dat");
  });
});

describe("niceTicks", () => {
  it("calculates 3-4 nice ticks covering the range", () => {
    expect(niceTicks(50, 70)).toEqual([50, 60, 70]);
    expect(niceTicks(52, 68)).toEqual([50, 60, 70]);
    expect(niceTicks(0, 100)).toEqual([0, 50, 100]);
    expect(niceTicks(0, 8500)).toEqual([0, 5000, 10000]);
    expect(niceTicks(0, 21)).toEqual([0, 10, 20, 30]);
  });

  it("handles decimal values", () => {
    expect(niceTicks(-0.4, 0.6)).toEqual([-0.5, 0, 0.5, 1]);
  });

  it("covers SpO2 95.8-97.2 tightly with <= 4 ticks", () => {
    const ticks = niceTicks(95.8, 97.2);
    expect(ticks.length).toBeLessThanOrEqual(4);
    expect(ticks[0]).toBeLessThanOrEqual(95.8);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(97.2);
  });

  it("covers HRV 9-41 tightly with <= 4 ticks and span under 60", () => {
    const ticks = niceTicks(9, 41);
    expect(ticks.length).toBeLessThanOrEqual(4);
    expect(ticks[0]).toBeLessThanOrEqual(9);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(41);
    expect(ticks[ticks.length - 1] - ticks[0]).toBeLessThan(60);
  });

  it("covers negative range -0.3 to 0.25 with <= 4 ticks", () => {
    const ticks = niceTicks(-0.3, 0.25);
    expect(ticks.length).toBeLessThanOrEqual(4);
    expect(ticks[0]).toBeLessThanOrEqual(-0.3);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(0.25);
  });

  it("handles identical or invalid bounds", () => {
    expect(niceTicks(50, 50)).toEqual([50]);
    expect(niceTicks(70, 50)).toEqual([70]);
  });
});

describe("geometry helpers", () => {
  it("maps value to y", () => {
    // minVal 0 -> plotBottom 100, maxVal 100 -> plotTop 10
    expect(mapValueToY(0, 0, 100, 10, 100)).toBe(100);
    expect(mapValueToY(100, 0, 100, 10, 100)).toBe(10);
    expect(mapValueToY(50, 0, 100, 10, 100)).toBe(55);
  });

  it("maps point index to x", () => {
    expect(pointX(0, 5, 20, 100)).toBe(20);
    expect(pointX(4, 5, 20, 100)).toBe(100);
    expect(pointX(2, 5, 20, 100)).toBe(60);
    expect(pointX(0, 1, 20, 100)).toBe(60);
  });

  it("finds nearest index from pointer x", () => {
    // 5 points (0, 1, 2, 3, 4) from x=20 to x=100 (steps of 20: 20, 40, 60, 80, 100)
    expect(findNearestIndex(15, 5, 20, 100)).toBe(0);
    expect(findNearestIndex(20, 5, 20, 100)).toBe(0);
    expect(findNearestIndex(28, 5, 20, 100)).toBe(0);
    expect(findNearestIndex(32, 5, 20, 100)).toBe(1);
    expect(findNearestIndex(61, 5, 20, 100)).toBe(2);
    expect(findNearestIndex(105, 5, 20, 100)).toBe(4);
    expect(findNearestIndex(50, 1, 20, 100)).toBe(0);
  });
});

describe("formatDateRangeCzech", () => {
  it("formats start and end dates as d. M. – d. M.", () => {
    expect(formatDateRangeCzech("2026-10-01", "2026-10-30")).toBe("1. 10. – 30. 10.");
    expect(formatDateRangeCzech("2026-09-25", "2026-10-25")).toBe("25. 9. – 25. 10.");
    expect(formatDateRangeCzech("", "")).toBe("");
  });
});
