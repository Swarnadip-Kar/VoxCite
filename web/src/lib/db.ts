import dns from "node:dns";
import net from "node:net";
import { Pool } from "pg";

declare global {
  var __voxcitePgPool: Pool | undefined;
}

const fallbackResolver = new dns.Resolver();
fallbackResolver.setServers(["1.1.1.1", "8.8.8.8"]);

function lookupWithFallback(
  hostname: string,
  options: dns.LookupOneOptions | dns.LookupAllOptions,
  callback: (
    err: NodeJS.ErrnoException | null,
    address: string | dns.LookupAddress[],
    family?: number,
  ) => void,
): void {
  dns.lookup(hostname, options, (err, address, family) => {
    if (!err) {
      callback(null, address, family);
      return;
    }

    fallbackResolver.resolve4(hostname, (resolveErr, addresses) => {
      if (resolveErr || !addresses || addresses.length === 0) {
        callback(err, address, family);
        return;
      }
      if ("all" in options && options.all) {
        callback(
          null,
          addresses.map((addr) => ({ address: addr, family: 4 })),
        );
      } else {
        callback(null, addresses[0], 4);
      }
    });
  });
}

class FallbackLookupSocket extends net.Socket {
  override connect(...args: unknown[]): this {
    if (
      args.length >= 2 &&
      typeof args[0] === "number" &&
      typeof args[1] === "string"
    ) {
      const port = args[0];
      const host = args[1];
      return super.connect({
        port,
        host,
        lookup: lookupWithFallback as unknown as net.LookupFunction,
      });
    }
    return super.connect(...(args as Parameters<net.Socket["connect"]>));
  }
}

export function hasDatabaseUrl(): boolean {
  return Boolean(process.env.DATABASE_URL?.trim());
}

export function getPool(): Pool {
  const connectionString = process.env.DATABASE_URL?.trim();
  if (!connectionString) {
    throw new Error("DATABASE_URL is not configured.");
  }

  if (!globalThis.__voxcitePgPool) {
    globalThis.__voxcitePgPool = new Pool({
      connectionString,
      max: 3,
      idleTimeoutMillis: 20_000,
      connectionTimeoutMillis: 8_000,
      stream: () => new FallbackLookupSocket(),
    });
  }

  return globalThis.__voxcitePgPool;
}
