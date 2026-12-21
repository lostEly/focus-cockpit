// @vitest-environment node
import net from "node:net";
import { afterEach, describe, expect, it } from "vitest";
import { buildTauriArgs, findAvailablePort } from "./tauri.mjs";

const openServers = [];

function occupyPort(port = 0, host = "127.0.0.1") {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.once("listening", () => {
      openServers.push(server);
      const address = server.address();
      resolve(typeof address === "object" && address ? address.port : port);
    });
    server.listen({ port, host, exclusive: true });
  });
}

function closeServer(server) {
  return new Promise((resolve) => server.close(() => resolve()));
}

afterEach(async () => {
  while (openServers.length > 0) {
    const server = openServers.pop();
    await closeServer(server);
  }
});

describe("findAvailablePort", () => {
  it("returns the preferred port when free", async () => {
    const port = await occupyPort(0);
    const server = openServers.pop();
    await closeServer(server);

    const chosen = await findAvailablePort(port, 5);
    expect(chosen).toBe(port);
  });

  it("skips a single occupied port", async () => {
    const basePort = await occupyPort(0);
    const chosen = await findAvailablePort(basePort, 5);
    expect(chosen).toBe(basePort + 1);
  });

  it("skips multiple consecutive occupied ports", async () => {
    const basePort = await occupyPort(0);
    try {
      await occupyPort(basePort + 1);
    } catch {
      // If basePort + 1 was already held externally, verify via mock checker too.
      const occupied = new Set([basePort, basePort + 1]);
      const chosen = await findAvailablePort(
        basePort,
        5,
        async (candidate) => !occupied.has(candidate)
      );
      expect(chosen).toBe(basePort + 2);
      return;
    }

    const chosen = await findAvailablePort(basePort, 5);
    expect(chosen).toBe(basePort + 2);
  });
});

describe("buildTauriArgs", () => {
  it("leaves non-dev commands unchanged", () => {
    const args = ["build", "--debug"];
    expect(buildTauriArgs(args, 1421, 1420)).toBe(args);
  });

  it("leaves dev help commands unchanged", () => {
    const shortHelp = ["dev", "-h"];
    const longHelp = ["dev", "--help"];
    expect(buildTauriArgs(shortHelp, 1421, 1420)).toBe(shortHelp);
    expect(buildTauriArgs(longHelp, 1421, 1420)).toBe(longHelp);
  });

  it("leaves dev args unchanged when using the default port", () => {
    const args = ["dev", "--no-watch"];
    expect(buildTauriArgs(args, 1420, 1420)).toBe(args);
  });

  it("injects --config devUrl override right after dev and before extra flags", () => {
    const result = buildTauriArgs(["dev", "--no-watch", "--", "--flag"], 1421, 1420);
    expect(result).toEqual([
      "dev",
      "--config",
      JSON.stringify({ build: { devUrl: "http://127.0.0.1:1421" } }),
      "--no-watch",
      "--",
      "--flag",
    ]);
  });
});
