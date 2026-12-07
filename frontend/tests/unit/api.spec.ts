import { afterEach, describe, it, expect, vi } from "vitest";

// We need to test the URL builder functions. Since they use import.meta.env,
// we test the logic directly.
describe("API URL builders", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("uses the API host for a storage path returned to Firebase Hosting", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://chatrag.example.run.app/api");
    const { resolveApiAssetUrl } = await import("../../src/api");
    expect(resolveApiAssetUrl("/api/storage/abc123/report.pdf"))
      .toBe("https://chatrag.example.run.app/api/storage/abc123/report.pdf");
    expect(resolveApiAssetUrl("https://storage.example/report.pdf"))
      .toBe("https://storage.example/report.pdf");
  });

  describe("getStorageUrl", () => {
    it("builds correct storage URL", async () => {
      const { getStorageUrl } = await import("../../src/api");
      const url = getStorageUrl("abc123", "report.pdf");
      // VITE_API_BASE_URL is not configured in the test environment so
      // getBaseUrl() falls back to '' (relative URL base).
      expect(url).toBe(`/api/storage/abc123/report.pdf`);
    });

    it("encodes special characters in file name", async () => {
      const { getStorageUrl } = await import("../../src/api");
      const url = getStorageUrl("abc123", "my file (1).pdf");
      expect(url).toContain("my%20file%20(1).pdf");
    });
  });
});
