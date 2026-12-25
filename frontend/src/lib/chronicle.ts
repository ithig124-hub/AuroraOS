import { useCallback, useEffect, useState } from "react";

export type ChronicleDevice = {
  id: string;
  label: string;
  platform: string;
  appVersion: string;
  lastIp: string;
  createdAt: string;
  lastSeenAt: string;
  online: boolean;
};

export type ChroniclePeer = {
  url: string;
  serverId: string;
  serverName: string;
  apiVersion: string;
};

export type ChronicleStatus = {
  connected: boolean;
  status: "connected" | "waiting";
  mode: "device" | "lan" | null;
  device: ChronicleDevice | null;
  peer: ChroniclePeer | null;
  paired: boolean;
  devices: ChronicleDevice[];
  message: string;
  attempts: number;
  checkedAt: string | null;
  lastConnectedAt: string | null;
  intervalSeconds: number;
  probes: number;
  service: string;
  apiVersion: string;
  serverId: string;
  serverName: string;
  apiBase: string;
  port: number;
  urls: string[];
  pairing: { required: boolean; hint: string; qr: { url: string; invite: string } };
  discovery: {
    hostnames: string[];
    services: string[];
    port: number;
    advertised: boolean;
    reason: string;
    addresses: string[];
  };
};

export type ChroniclePairRequest = {
  pending: boolean;
  requestId: string | null;
  pairToken: string | null;
  state: string;
  reason: string;
  createdAt: string | null;
  expiresAt: number | null;
  expiresInSeconds: number;
  serverId: string;
  serverName: string;
  codeRequired: boolean;
  paired: boolean;
  connected: boolean;
  source: string;
  deviceLabel: string;
  platform: string;
  appVersion: string;
  requesterIp: string;
  approved: boolean;
  approvedAt: string | null;
  requiresApproval: boolean;
};

export function normalisePairRequest(payload: unknown): ChroniclePairRequest {
  const raw = asRecord(payload);
  return {
    pending: Boolean(raw.pending),
    requestId: asString(raw.requestId) || null,
    pairToken: asString(raw.pairToken) || null,
    state: asString(raw.state, "none"),
    reason: asString(raw.reason),
    createdAt: asString(raw.createdAt) || null,
    expiresAt: asNumber(raw.expiresAt) || null,
    expiresInSeconds: asNumber(raw.expiresInSeconds),
    serverId: asString(raw.serverId),
    serverName: asString(raw.serverName, "AuroraOS"),
    codeRequired: Boolean(raw.codeRequired),
    paired: Boolean(raw.paired),
    connected: Boolean(raw.connected),
    source: asString(raw.source),
    deviceLabel: asString(raw.deviceLabel),
    platform: asString(raw.platform),
    appVersion: asString(raw.appVersion),
    requesterIp: asString(raw.requesterIp),
    approved: Boolean(raw.approved),
    approvedAt: asString(raw.approvedAt) || null,
    requiresApproval: Boolean(raw.requiresApproval),
  };
}

export type StatusBarData = {
  time: string;
  epoch: number;
  timezone: string;
  hostname: string;
  wifi: {
    connected: boolean;
    kind: string;
    interface: string | null;
    address: string | null;
    ssid: string | null;
    label: string;
  };
  battery: { present: boolean; percent: number | null; charging: boolean; label: string };
  chronicle: {
    connected: boolean;
    status: string;
    mode: string | null;
    message: string;
    label: string | null;
    paired: boolean;
    attempts: number;
    checkedAt: string | null;
  };
};

export const CHRONICLE_BASE = "/api/chronicle/v1";

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function normaliseDevice(value: unknown): ChronicleDevice | null {
  const raw = asRecord(value);
  const id = asString(raw.id);
  if (!id) return null;
  return {
    id,
    label: asString(raw.label, "Android device"),
    platform: asString(raw.platform, "android"),
    appVersion: asString(raw.appVersion),
    lastIp: asString(raw.lastIp),
    createdAt: asString(raw.createdAt),
    lastSeenAt: asString(raw.lastSeenAt),
    online: Boolean(raw.online),
  };
}

/** Never trust the network shape: every field gets a safe default. */
export function normaliseChronicleStatus(payload: unknown): ChronicleStatus {
  const raw = asRecord(payload);
  const devices = (Array.isArray(raw.devices) ? raw.devices : [])
    .map(normaliseDevice)
    .filter((item): item is ChronicleDevice => item !== null);
  const rawDevice = normaliseDevice(raw.device);
  const rawPeer = asRecord(raw.peer);
  const peer: ChroniclePeer | null = asString(rawPeer.url)
    ? {
        url: asString(rawPeer.url),
        serverId: asString(rawPeer.serverId),
        serverName: asString(rawPeer.serverName, "AuroraOS"),
        apiVersion: asString(rawPeer.apiVersion, "v1"),
      }
    : null;
  const pairing = asRecord(raw.pairing);
  const qr = asRecord(pairing.qr);
  const connected = Boolean(raw.connected) && (rawDevice !== null || peer !== null || devices.some((d) => d.online));
  const mode: ChronicleStatus["mode"] =
    raw.mode === "device" || raw.mode === "lan" ? raw.mode : connected ? (rawDevice ? "device" : "lan") : null;
  const urls = (Array.isArray(raw.urls) ? raw.urls : []).filter((item): item is string => typeof item === "string");
  const discovery = asRecord(raw.discovery);
  return {
    connected,
    status: connected ? "connected" : "waiting",
    mode,
    device: rawDevice ?? devices.find((item) => item.online) ?? null,
    peer,
    paired: Boolean(raw.paired) || devices.length > 0,
    devices,
    message: asString(raw.message, connected ? "Chronicle is connected." : "Chronicle is not running yet. Aurora keeps looking for it on the local network."),
    attempts: asNumber(raw.attempts),
    checkedAt: asString(raw.checkedAt) || null,
    lastConnectedAt: asString(raw.lastConnectedAt) || null,
    intervalSeconds: Math.max(1, asNumber(raw.intervalSeconds, 8)),
    probes: asNumber(raw.probes),
    service: asString(raw.service, "chronicle"),
    apiVersion: asString(raw.apiVersion, "v1"),
    serverId: asString(raw.serverId),
    serverName: asString(raw.serverName, "AuroraOS"),
    apiBase: asString(raw.apiBase, CHRONICLE_BASE),
    port: asNumber(raw.port, 8788),
    urls,
    pairing: {
      required: Boolean(pairing.required),
      hint: asString(pairing.hint, "Type any invite code, for example aurora."),
      qr: { url: asString(qr.url), invite: asString(qr.invite) },
    },
    discovery: {
      hostnames: (Array.isArray(discovery.hostnames) ? discovery.hostnames : []).filter(
        (item): item is string => typeof item === "string",
      ),
      services: (Array.isArray(discovery.services) ? discovery.services : []).filter(
        (item): item is string => typeof item === "string",
      ),
      port: asNumber(discovery.port, 8788),
      advertised: Boolean(discovery.advertised),
      reason: asString(discovery.reason),
      addresses: (Array.isArray(discovery.addresses) ? discovery.addresses : []).filter(
        (item): item is string => typeof item === "string",
      ),
    },
  };
}

/** Call the Chronicle routes, which live outside the /api/v1 prefix. */
export async function chronicleRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(init.body ? { "Content-Type": "application/json" } : {}),
    ...((init.headers as Record<string, string> | undefined) ?? {}),
  };
  let response: Response;
  try {
    response = await fetch(CHRONICLE_BASE + path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new Error("Aurora could not be reached. Check that the Pi is on and on the same network.");
  }
  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const error = asRecord(asRecord(payload).error);
    const message = asString(error.message) || (payload === null && text ? "Aurora sent a page instead of a status reply. Try again." : `Request failed (${response.status}).`);
    throw new Error(message);
  }
  return payload as T;
}

export function useChronicleStatus(pollMs = 5000) {
  const [data, setData] = useState<ChronicleStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const result = await chronicleRequest<unknown>("/status");
      setData(normaliseChronicleStatus(result));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach Aurora.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), pollMs);
    return () => window.clearInterval(timer);
  }, [load, pollMs]);

  return {
    data,
    error,
    loading,
    reload: load,
    setData: (value: unknown) => setData(value === null ? null : normaliseChronicleStatus(value)),
  };
}
