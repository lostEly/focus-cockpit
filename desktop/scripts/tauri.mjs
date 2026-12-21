import { spawn } from "node:child_process";
import fs from "node:fs";
import { createRequire } from "node:module";
import net from "node:net";
import { fileURLToPath } from "node:url";

const DEFAULT_DEV_PORT = 1420;
const MAX_PORT_ATTEMPTS = 50;

/**
 * Checks whether a TCP port can be bound on the given host.
 * Resolves `true` for IPv6 when IPv6 is unavailable on the host OS.
 */
export function isPortAvailable(port, host = "127.0.0.1") {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();

    server.once("error", (err) => {
      if (err && (err.code === "EADDRINUSE" || err.code === "EACCES")) {
        resolve(false);
        return;
      }
      if (
        host === "::1" &&
        err &&
        (err.code === "EADDRNOTAVAIL" || err.code === "EAFNOSUPPORT")
      ) {
        resolve(true);
        return;
      }
      resolve(false);
    });

    server.once("listening", () => {
      server.close(() => resolve(true));
    });

    server.listen({ port, host, exclusive: true });
  });
}

/**
 * Ensures the port is free on both IPv4 (127.0.0.1) and IPv6 (::1) loopback.
 */
export async function isLoopbackPortFree(port) {
  const ipv4Free = await isPortAvailable(port, "127.0.0.1");
  if (!ipv4Free) {
    return false;
  }
  return isPortAvailable(port, "::1");
}

function getEphemeralPort(host = "127.0.0.1") {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", reject);
    server.once("listening", () => {
      const address = server.address();
      const port = address && typeof address === "object" ? address.port : 0;
      server.close((closeErr) => {
        if (closeErr) {
          reject(closeErr);
          return;
        }
        resolve(port);
      });
    });
    server.listen({ port: 0, host, exclusive: true });
  });
}

/**
 * Finds the first free loopback port starting from `preferredPort`.
 * Falls back to an OS-assigned ephemeral port if all sequential attempts are occupied.
 */
export async function findAvailablePort(
  preferredPort = DEFAULT_DEV_PORT,
  maxAttempts = MAX_PORT_ATTEMPTS,
  checkFree = isLoopbackPortFree
) {
  for (let offset = 0; offset < maxAttempts; offset += 1) {
    const candidate = preferredPort + offset;
    if (candidate > 65535) {
      break;
    }
    if (await checkFree(candidate)) {
      return candidate;
    }
  }
  return getEphemeralPort("127.0.0.1");
}

/**
 * Builds the CLI arguments for Tauri, overriding `build.devUrl` when `dev`
 * uses a port different from `defaultPort`.
 */
export function buildTauriArgs(cliArgs, port, defaultPort = DEFAULT_DEV_PORT) {
  if (
    cliArgs[0] !== "dev" ||
    cliArgs.includes("-h") ||
    cliArgs.includes("--help") ||
    port === defaultPort
  ) {
    return cliArgs;
  }

  const configOverride = JSON.stringify({
    build: {
      devUrl: `http://127.0.0.1:${port}`,
    },
  });

  return ["dev", "--config", configOverride, ...cliArgs.slice(1)];
}

function parsePreferredPort(rawValue, fallback = DEFAULT_DEV_PORT) {
  const parsed = Number(rawValue);
  if (Number.isInteger(parsed) && parsed > 0 && parsed <= 65535) {
    return parsed;
  }
  return fallback;
}

async function main() {
  const require = createRequire(import.meta.url);
  const tauriCliPath = require.resolve("@tauri-apps/cli/tauri.js");

  const args = process.argv.slice(2);
  const isDev =
    args[0] === "dev" && !args.includes("-h") && !args.includes("--help");

  let finalArgs = args;
  let env = process.env;

  if (isDev) {
    const preferredPort = parsePreferredPort(
      process.env.VITE_DEV_PORT,
      DEFAULT_DEV_PORT
    );
    const port = await findAvailablePort(preferredPort);
    if (port !== preferredPort) {
      console.error(
        `[tauri-dev] Port ${preferredPort} is already in use; using http://127.0.0.1:${port}`
      );
    }
    finalArgs = buildTauriArgs(args, port, DEFAULT_DEV_PORT);
    env = { ...process.env, VITE_DEV_PORT: String(port) };
  }

  const child = spawn(process.execPath, [tauriCliPath, ...finalArgs], {
    stdio: "inherit",
    env,
  });

  const forwardSignal = (signal) => {
    if (!child.killed) {
      child.kill(signal);
    }
  };

  process.on("SIGINT", () => forwardSignal("SIGINT"));
  process.on("SIGTERM", () => forwardSignal("SIGTERM"));

  child.on("exit", (code, signal) => {
    if (signal === "SIGINT") {
      process.exit(130);
    }
    if (signal === "SIGTERM") {
      process.exit(143);
    }
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code ?? 1);
  });

  child.on("error", (err) => {
    console.error("[tauri-dev] Failed to launch Tauri CLI:", err);
    process.exit(1);
  });
}

const currentFile = fs.realpathSync(fileURLToPath(import.meta.url));
const entryFile = process.argv[1] ? fs.realpathSync(process.argv[1]) : "";
if (currentFile === entryFile) {
  main().catch((err) => {
    console.error("[tauri-dev] Error:", err);
    process.exit(1);
  });
}
