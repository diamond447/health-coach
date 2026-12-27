import { formatSyncTime } from "../helpers";

interface OfflineBannerProps {
  asOf?: string | null;
  /** Nothing is saved for this screen either. */
  failed?: boolean;
}

export function OfflineBanner({ asOf, failed }: OfflineBannerProps) {
  const time = asOf ? formatSyncTime(asOf) : null;
  let label = time ? `Offline – data z hodinek ${time}` : "Offline – zobrazena uložená data";
  if (failed) label = "Data se nepodařilo načíst";

  return (
    <div
      role="status"
      style={{
        position: "sticky",
        top: 0,
        zIndex: 90,
        background: "#F5C542",
        color: "#0B0D10",
        padding: "8px 16px",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: "8px",
        fontSize: "13px",
        fontWeight: 600,
      }}
    >
      <svg
        width="16"
        height="16"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <line x1="1" y1="1" x2="23" y2="23" />
        <path d="M16.72 11.06A10.94 10.94 0 0 1 19 12.55" />
        <path d="M5 12.55a10.94 10.94 0 0 1 5.17-2.39" />
        <path d="M10.71 5.05A16 16 0 0 1 22.58 9" />
        <path d="M1.42 9a15.91 15.91 0 0 1 4.7-2.88" />
        <path d="M8.53 16.11a6 6 0 0 1 6.95 0" />
        <line x1="12" y1="20" x2="12.01" y2="20" />
      </svg>
      <span>{label}</span>
    </div>
  );
}
