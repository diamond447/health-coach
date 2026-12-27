import { render } from "preact";
import { App } from "./App";

const root = document.getElementById("app");
if (root) {
  render(<App />, root);
}

// Register service worker if supported
if ("serviceWorker" in navigator && import.meta.env.MODE !== "test") {
  // A new version took over. An installed app may stay open for weeks: switch to the new code
  // once nobody is looking.
  if (navigator.serviceWorker.controller) {
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      const reloadHidden = () => {
        if (document.visibilityState === "hidden") window.location.reload();
      };
      document.addEventListener("visibilitychange", reloadHidden);
      reloadHidden();
    });
  }
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register("/sw.js")
      .catch((err) => {
        // SW registration failed (e.g. self-signed cert or insecure origin)
        console.warn("Service worker registration failed:", err);
      });
  });
}
