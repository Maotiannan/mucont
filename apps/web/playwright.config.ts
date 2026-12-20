import { defineConfig } from "@playwright/test";

const isolatedWebBaseUrl = process.env.MU_CONTRACT_E2E_WEB_BASE_URL ?? "http://localhost:3029/mucont";
const localBrowserChannel = process.env.MU_CONTRACT_E2E_BROWSER_CHANNEL === "chrome" ? "chrome" : undefined;

export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: isolatedWebBaseUrl,
    channel: localBrowserChannel,
    screenshot: "only-on-failure",
    trace: "off",
    video: "off",
  },
  projects: [
    { name: "desktop-1440x900", use: { viewport: { width: 1440, height: 900 } } },
    { name: "laptop-1366x768", use: { viewport: { width: 1366, height: 768 } } },
    { name: "narrow-desktop-1024x768", use: { viewport: { width: 1024, height: 768 } } },
    { name: "short-desktop-1280x640", use: { viewport: { width: 1280, height: 640 } } },
    { name: "mobile-390x844", use: { viewport: { width: 390, height: 844 } } },
  ],
});
