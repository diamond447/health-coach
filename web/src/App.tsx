import { useEffect, useState } from "preact/hooks";
import { apiState } from "./api";
import { OfflineBanner } from "./components/OfflineBanner";
import { ScreenBoundary } from "./components/ScreenBoundary";
import { SessionExpiryBanner } from "./components/SessionExpiryBanner";
import { TabBar } from "./components/TabBar";
import { getTodayString } from "./helpers";
import { lazyScreen } from "./lazyScreen";
import { MainScreen } from "./screens/MainScreen";

// The start screen ships in the main bundle; the others are chunks loaded on first use
// (and precached by the service worker).
const ActivityScreen = lazyScreen(() =>
  import("./screens/ActivityScreen").then((m) => m.ActivityScreen),
);
const CalendarScreen = lazyScreen(() =>
  import("./screens/CalendarScreen").then((m) => m.CalendarScreen),
);
const HealthspanScreen = lazyScreen(() =>
  import("./screens/HealthspanScreen").then((m) => m.HealthspanScreen),
);
const JournalScreen = lazyScreen(() =>
  import("./screens/JournalScreen").then((m) => m.JournalScreen),
);
const NightScreen = lazyScreen(() =>
  import("./screens/NightScreen").then((m) => m.NightScreen),
);
const NutritionScreen = lazyScreen(() =>
  import("./screens/NutritionScreen").then((m) => m.NutritionScreen),
);
const RecoveryScreen = lazyScreen(() =>
  import("./screens/RecoveryScreen").then((m) => m.RecoveryScreen),
);
const ReportScreen = lazyScreen(() =>
  import("./screens/ReportScreen").then((m) => m.ReportScreen),
);
const SleepScreen = lazyScreen(() =>
  import("./screens/SleepScreen").then((m) => m.SleepScreen),
);
const StrainScreen = lazyScreen(() =>
  import("./screens/StrainScreen").then((m) => m.StrainScreen),
);
const TrendsScreen = lazyScreen(() =>
  import("./screens/TrendsScreen").then((m) => m.TrendsScreen),
);

export interface RouteLocation {
  path: string;
  date: string;
  end?: string;
  days?: 7 | 30 | 90;
  period?: "week" | "month";
}

function parseLocation(): RouteLocation {
  if (typeof window === "undefined") {
    return { path: "/", date: getTodayString() };
  }
  const path = window.location.pathname || "/";
  const params = new URLSearchParams(window.location.search);
  // Today never stays in the URL: after midnight it would mean yesterday.
  if (params.get("date") === getTodayString()) {
    params.delete("date");
    const query = params.toString();
    window.history.replaceState({}, "", window.location.pathname + (query && `?${query}`));
  }
  const date = params.get("date") || getTodayString();
  const end = params.get("end") || undefined;
  const daysNum = Number(params.get("days"));
  const days: 7 | 30 | 90 | undefined =
    daysNum === 7 || daysNum === 30 || daysNum === 90 ? daysNum : undefined;
  const periodParam = params.get("period");
  const period: "week" | "month" | undefined =
    periodParam === "week" || periodParam === "month" ? periodParam : undefined;
  return { path, date, end, days, period };
}

export function App() {
  const [route, setRoute] = useState(parseLocation);
  const [sessionExpired, setSessionExpired] = useState(apiState.sessionExpired);
  const [isOffline, setIsOffline] = useState(apiState.isOffline);
  const [offlineAsOf, setOfflineAsOf] = useState(apiState.offlineAsOf);
  const [loadFailed, setLoadFailed] = useState(apiState.loadFailed);

  useEffect(() => {
    const unsub = apiState.subscribe(() => {
      setSessionExpired(apiState.sessionExpired);
      setIsOffline(apiState.isOffline);
      setOfflineAsOf(apiState.offlineAsOf);
      setLoadFailed(apiState.loadFailed);
    });
    return unsub;
  }, []);

  useEffect(() => {
    const handlePopState = () => {
      setRoute(parseLocation());
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  // The app stays open overnight, on the phone in the background, on a desktop in front.
  useEffect(() => {
    let today = getTodayString();
    const followToday = () => {
      if (today === getTodayString()) return;
      today = getTodayString();
      setRoute(parseLocation());
    };
    const timer = setInterval(followToday, 60_000);
    document.addEventListener("visibilitychange", followToday);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", followToday);
    };
  }, []);

  // Intercept anchor clicks for client-side routing
  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      const target = (e.target as HTMLElement).closest("a");
      if (!target) return;

      const href = target.getAttribute("href");
      if (!href) return;

      // Allow external links, anchor links, and modified clicks
      if (
        href.startsWith("http") ||
        href.startsWith("//") ||
        href.startsWith("#") ||
        e.ctrlKey ||
        e.metaKey ||
        e.shiftKey ||
        target.target === "_blank"
      ) {
        return;
      }

      e.preventDefault();
      window.history.pushState({}, "", href);
      setRoute(parseLocation());
      window.scrollTo(0, 0);
    };

    document.addEventListener("click", handleClick);
    return () => document.removeEventListener("click", handleClick);
  }, []);

  const handleDateChange = (newDate: string) => {
    const params = new URLSearchParams(window.location.search);
    params.set("date", newDate);
    params.delete("end");
    const newUrl = `${route.path}?${params.toString()}`;
    window.history.pushState({}, "", newUrl);
    setRoute(parseLocation());
  };

  // Opens a day of the calendar. The calendar's own URL keeps the day, so Back returns to
  // its month.
  const handleCalendarDay = (day: string) => {
    window.history.replaceState({}, "", `${route.path}?date=${day}`);
    window.history.pushState({}, "", `/?date=${day}`);
    setRoute(parseLocation());
    window.scrollTo(0, 0);
  };

  const handleTrendsNavigate = (newEnd: string | undefined, newDays: 7 | 30 | 90) => {
    const params = new URLSearchParams();
    if (newEnd && newEnd < getTodayString()) {
      params.set("end", newEnd);
    }
    params.set("days", String(newDays));
    const newUrl = `${route.path}?${params.toString()}`;
    window.history.pushState({}, "", newUrl);
    setRoute(parseLocation());
  };

  const handleReportNavigate = (newEnd: string | undefined, newPeriod: "week" | "month") => {
    const params = new URLSearchParams();
    if (newEnd && newEnd < getTodayString()) {
      params.set("end", newEnd);
    }
    params.set("period", newPeriod);
    const newUrl = `${route.path}?${params.toString()}`;
    window.history.pushState({}, "", newUrl);
    setRoute(parseLocation());
  };

  // Screen rendering
  let content = <MainScreen date={route.date} onDateChange={handleDateChange} />;
  const normalizedPath = route.path.replace(/\/+$/, "") || "/";

  switch (normalizedPath) {
    case "/":
      content = <MainScreen date={route.date} onDateChange={handleDateChange} />;
      break;
    case "/recovery":
      content = <RecoveryScreen date={route.date} />;
      break;
    case "/aktivita":
      content = <ActivityScreen date={route.date} />;
      break;
    case "/noc":
      content = <NightScreen date={route.date} />;
      break;
    case "/spanek":
      content = <SleepScreen date={route.date} onDateChange={handleDateChange} />;
      break;
    case "/strain":
      content = <StrainScreen date={route.date} onDateChange={handleDateChange} />;
      break;
    case "/jidlo":
      content = <NutritionScreen date={route.date} onDateChange={handleDateChange} />;
      break;
    case "/trendy":
      content = (
        <TrendsScreen
          end={route.end}
          days={route.days}
          onNavigate={handleTrendsNavigate}
        />
      );
      break;
    case "/kalendar":
      content = <CalendarScreen date={route.date} onDayOpen={handleCalendarDay} />;
      break;
    case "/denik":
      content = <JournalScreen key={getTodayString()} date={route.date} />;
      break;
    case "/prehled":
      content = (
        <ReportScreen
          end={route.end}
          period={route.period}
          onNavigate={handleReportNavigate}
        />
      );
      break;
    case "/healthspan":
      content = <HealthspanScreen />;
      break;
    default:
      content = <MainScreen date={route.date} onDateChange={handleDateChange} />;
      break;
  }

  return (
    <div
      style={{
        width: "100%",
        maxWidth: "480px",
        minHeight: "100vh",
        margin: "0 auto",
        display: "flex",
        flexDirection: "column",
        background: "#0B0D10",
        color: "#F2F4F7",
        boxSizing: "border-box",
      }}
    >
      {sessionExpired && <SessionExpiryBanner />}
      {isOffline && !sessionExpired && <OfflineBanner asOf={offlineAsOf} failed={loadFailed} />}

      <main
        style={{
          // The bottom padding keeps the last card clear of the fixed tab bar.
          padding:
            "max(16px, env(safe-area-inset-top, 16px)) 16px calc(88px + env(safe-area-inset-bottom, 0px)) 16px",
          display: "flex",
          flexDirection: "column",
          gap: "16px",
          flexGrow: 1,
        }}
      >
        <ScreenBoundary
          resetKey={`${normalizedPath}?${
            typeof window !== "undefined" ? window.location.search : route.date
          }`}
        >
          {content}
        </ScreenBoundary>
      </main>

      <TabBar currentPath={normalizedPath} date={route.date} />
    </div>
  );
}
