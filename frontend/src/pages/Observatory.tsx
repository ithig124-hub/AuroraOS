import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar, Callout, Empty, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { bytes, duration, pct, rate, relative, timeOnly } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { HistoryPoint, ProcessInfo, ServiceInfo, SystemSummary } from "../lib/types";

type Range = "1h" | "6h" | "24h";

type LogLine = { ts: string; level: string; source: string; message: string };
type LogResponse = { available: boolean; reason?: string; lines: LogLine[]; total: number; page: number; pages: number };

export function Observatory() {
  const toast = useToast();
  const [range, setRange] = useState<Range>("1h");
  const [restarting, setRestarting] = useState<string | null>(null);
  const summary = useApi<SystemSummary>("/system/summary", { poll: 5000 });
  const history = useApi<{ points: HistoryPoint[]; interval: number }>(`/system/history?range=${range}`, { poll: 15000 });
  const processes = useApi<{ items: ProcessInfo[]; available: boolean; reason?: string }>("/system/processes?limit=25", { poll: 8000 });
  const services = useApi<{ items: ServiceInfo[]; available: boolean; reason?: string; running?: number }>("/system/services", { poll: 15000 });
  const network = useApi<{ addresses: { interface: string; family: string; address: string }[]; interfaces: { interface: string; rx: number; tx: number; errors: number; drops: number }[] }>("/system/network", { poll: 15000 });
  const info = useApi<{ platform: { hostname: string; os_name: string; kernel: string; machine: string }; uptime_s: number; boot_time: number }>("/system/info");
  const [level, setLevel] = useState("");
  const [logQuery, setLogQuery] = useState("");
  const [logPage, setLogPage] = useState(1);
  const logs = useApi<LogResponse>(`/system/logs?per_page=80&page=${logPage}${level ? `&level=${level}` : ""}${logQuery ? `&q=${encodeURIComponent(logQuery)}` : ""}`, { poll: 20000 });
  const [allServices, setAllServices] = useState(false);

  async function restart(service: ServiceInfo) {
    setRestarting(service.unit);
    try {
      await api(`/system/services/${encodeURIComponent(service.unit)}/restart`, { method: "POST" });
      toast("success", `${service.unit} restarted`);
      void services.reload(true);
    } catch (err) {
      toast("error", `${service.unit} did not restart`, err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setRestarting(null);
    }
  }

  const sample = summary.data?.metrics.sample ?? null;
  const points = history.data?.points ?? [];
  const cores = sample?.cpu_per_core ?? [];
  const visibleServices = useMemo(() => {
    const items = services.data?.items ?? [];
    return (allServices ? items : items.filter((item) => item.aurora || ["ssh.service", "smbd.service", "nginx.service"].includes(item.unit))).slice(0, 40);
  }, [services.data, allServices]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">System</p>
          <h1>Observatory</h1>
          <p>Real CPU, memory, network and uptime samples. A sensor the kernel does not expose is reported as unavailable — never as zero.</p>
        </div>
        <div className="page-actions">
          <div className="range-tabs" role="group" aria-label="History range">
            {(["1h", "6h", "24h"] as Range[]).map((value) => (
              <button key={value} className={range === value ? "active" : ""} onClick={() => setRange(value)}>{value}</button>
            ))}
          </div>
        </div>
      </div>

      <section className="grid grid-metrics">
        <div className="glass metric">
          <div className="top"><Icon name="cpu" size={16} /><span>CPU</span></div>
          <div className="value">{sample ? pct(sample.cpu_pct) : "—"}</div>
          <div className="sub"><span>Load {sample?.load1 ?? "unavailable"}</span><span>{sample?.ts ? timeOnly(sample.ts) : "—"}</span></div>
        </div>
        <div className="glass metric">
          <div className="top"><Icon name="memory" size={16} /><span>Memory</span></div>
          <div className="value">{sample ? bytes(sample.mem_used) : "—"}</div>
          <Bar value={sample?.mem_pct ?? null} label="Memory usage" />
          <div className="sub"><span>{sample ? bytes(sample.mem_total) : "—"} total</span><span>{sample?.swap_used !== null && sample?.swap_used !== undefined ? `${bytes(sample.swap_used)} swap` : "swap unavailable"}</span></div>
        </div>
        <div className="glass metric">
          <div className="top"><Icon name="thermometer" size={16} /><span>Temperature</span></div>
          <div className="value">{sample?.temp_c !== null && sample?.temp_c !== undefined ? `${sample.temp_c.toFixed(1)}°` : "—"}</div>
          <div className="sub"><span>{sample?.temp_c !== null && sample?.temp_c !== undefined ? "Kernel sensor" : "Not exposed"}</span></div>
        </div>
        <div className="glass metric">
          <div className="top"><Icon name="clock" size={16} /><span>Uptime</span></div>
          <div className="value" style={{ fontSize: "1.4rem" }}>{sample ? duration(sample.uptime_s) : "—"}</div>
          <div className="sub"><span>{info.data ? `since ${new Date(info.data.boot_time * 1000).toLocaleDateString()}` : "—"}</span></div>
        </div>
      </section>

      <div className="glass panel">
        <div className="card-head">
          <div>
            <div className="label">Last {range}</div>
            <h2 style={{ marginTop: 4 }}>Resource history</h2>
          </div>
          <div className="row tiny faint">
            <span className="row" style={{ gap: 5 }}><i style={{ width: 9, height: 9, borderRadius: 3, background: "var(--accent)", display: "inline-block" }} /> CPU</span>
            <span className="row" style={{ gap: 5 }}><i style={{ width: 9, height: 9, borderRadius: 3, background: "var(--accent-2)", display: "inline-block" }} /> Memory</span>
            <Badge>{history.data ? `${points.length} points · ${history.data.interval}s` : "—"}</Badge>
          </div>
        </div>
        {history.error ? <Callout tone="danger">{history.error.message}</Callout> : <HistoryChart points={points} />}
        <div className="divider" />
        <div className="row between wrap tiny faint">
          <span>Network now: {rate(sample?.net_rx ?? null)} in · {rate(sample?.net_tx ?? null)} out</span>
          <span>Sampled {sample?.ts ? relative(sample.ts) : "—"}</span>
        </div>
      </div>

      <section className="grid grid-main">
        <div className="stack">
          <div className="glass panel">
            <div className="card-head"><div className="label">Per core</div><Badge>{cores.length} threads</Badge></div>
            {!cores.length ? <Empty icon="cpu" title="Per-core data unavailable">The sampler has not produced per-core readings yet.</Empty> : (
              <div className="cores">
                {cores.map((value, index) => (
                  <div className="core" key={index}>
                    <div className="top"><span>CPU{index}</span><b>{value.toFixed(0)}%</b></div>
                    <Bar value={value} label={`CPU${index} usage`} />
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="glass panel">
            <div className="card-head">
              <div><div className="label">Processes</div><h2 style={{ marginTop: 4 }}>Top consumers</h2></div>
              <button className="btn btn-sm btn-ghost" onClick={() => void processes.reload()} aria-label="Refresh processes"><Icon name="refresh" size={14} /></button>
            </div>
            {processes.data?.available === false ? <Callout tone="warn">{processes.data.reason}</Callout> : !processes.data?.items.length ? <Empty icon="cpu" title="No process data"><Spinner /></Empty> : (
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>PID</th><th>Process</th><th>User</th><th style={{ width: 90 }}>CPU</th><th>Memory</th></tr></thead>
                  <tbody>
                    {processes.data.items.map((process) => (
                      <tr key={process.pid}>
                        <td className="mono">{process.pid}</td>
                        <td><span className="truncate" style={{ display: "inline-block", maxWidth: 180 }} title={process.name}>{process.name}</span></td>
                        <td className="muted small">{process.user || "—"}</td>
                        <td><div className="row" style={{ gap: 7 }}><span className="mono tiny" style={{ minWidth: 38 }}>{process.cpu_pct.toFixed(1)}%</span><Bar value={Math.min(100, process.cpu_pct)} label={`${process.name} CPU usage`} /></div></td>
                        <td className="mono tiny">{bytes(process.rss)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="glass panel">
            <div className="card-head">
              <div><div className="label">Logs</div><h2 style={{ marginTop: 4 }}>Aurora journal</h2></div>
              <div className="row">
                <select value={level} onChange={(event) => { setLevel(event.target.value); setLogPage(1); }} aria-label="Filter by level" style={{ width: "auto" }}>
                  <option value="">All levels</option>
                  <option value="INFO">Info</option>
                  <option value="WARNING">Warning</option>
                  <option value="ERROR">Error</option>
                  <option value="DEBUG">Debug</option>
                </select>
              </div>
            </div>
            <div className="searchbox" style={{ marginBottom: 10 }}>
              <Icon name="search" size={14} />
              <input
                type="search"
                value={logQuery}
                onChange={(event) => { setLogQuery(event.target.value); setLogPage(1); }}
                placeholder="Search log lines…"
                aria-label="Search logs"
                style={{ border: 0, background: "transparent", padding: 0, minHeight: 0 }}
              />
            </div>
            {logs.data?.available === false ? <Callout tone="warn">{logs.data.reason}</Callout> : !logs.data?.lines.length ? <Empty icon="terminal" title="No matching log lines" /> : (
              <>
                <div className="log-view" tabIndex={0} role="log" aria-label="Log lines">
                  {logs.data.lines.map((line, index) => (
                    <div key={index} className={`log-line ${line.level === "ERROR" || line.level === "CRITICAL" ? "err" : line.level === "WARNING" ? "warn" : ""}`}>
                      <span className="t">{line.ts ? line.ts.slice(11, 19) : "—"}</span>
                      <span className="t">{line.level.padEnd(7)}</span>
                      <span>{line.message}</span>
                    </div>
                  ))}
                </div>
                <div className="row between wrap" style={{ marginTop: 10 }}>
                  <span className="tiny faint">{logs.data.total} matching lines · page {logs.data.page} of {logs.data.pages}</span>
                  <div className="row">
                    <button className="btn btn-sm" disabled={logPage <= 1} onClick={() => setLogPage(logPage - 1)}>Newer</button>
                    <button className="btn btn-sm" disabled={logPage >= (logs.data.pages || 1)} onClick={() => setLogPage(logPage + 1)}>Older</button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>

        <div className="stack">
          <div className="glass panel">
            <div className="card-head">
              <div><div className="label">Services</div><h2 style={{ marginTop: 4 }}>Service state</h2></div>
              <button className="btn btn-sm btn-ghost" onClick={() => setAllServices(!allServices)}>{allServices ? "Aurora only" : "Show all"}</button>
            </div>
            {services.data?.available === false ? <Callout tone="warn" title="systemd unavailable">{services.data.reason}</Callout> : (
              <>
                <div className="list">
                  {visibleServices.map((service) => (
                    <div className="list-item" key={service.unit}>
                      <span className="ico"><Icon name={service.aurora ? "sparkles" : "layers"} size={14} /></span>
                      <div className="meta grow">
                        <span className="truncate" style={{ fontSize: ".8rem" }}>{service.unit}</span>
                        <span className="truncate">{service.description || service.sub}</span>
                      </div>
                      <div className="row" style={{ gap: 5 }}>
                        <Badge tone={service.active === "active" ? "ok" : service.active === "failed" ? "danger" : "neutral"} dot>{service.active}</Badge>
                        {service.app_id ? (
                          <button
                            className="icon-btn"
                            style={{ width: 28, height: 28 }}
                            disabled={restarting === service.unit}
                            onClick={() => void restart(service)}
                            aria-label={`Restart ${service.unit}`}
                            title="Restart through the allowlisted helper"
                          >
                            <Icon name="restart" size={13} className={restarting === service.unit ? "spin" : ""} />
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ))}
                  {!visibleServices.length ? <Empty icon="layers" title="No services listed" /> : null}
                </div>
                <p className="tiny faint" style={{ marginTop: 10 }}>Start, stop and restart curated services from the App Garden. Aurora records every change in the audit log.</p>
              </>
            )}
          </div>

          <div className="glass panel">
            <div className="card-head"><div className="label">Network</div><Badge tone="info">LAN</Badge></div>
            <div className="stack" style={{ gap: 10 }}>
              {(network.data?.addresses ?? []).filter((address) => address.family === "AF_INET").map((address) => (
                <div className="row" key={`${address.interface}-${address.address}`}>
                  <Icon name="wifi" size={15} />
                  <div className="meta grow"><span style={{ fontSize: ".82rem" }} className="mono">{address.address}</span><span className="tiny faint">{address.interface}</span></div>
                </div>
              ))}
              {!network.data?.addresses.length ? <span className="tiny faint">No IPv4 addresses reported.</span> : null}
            </div>
            <div className="divider" />
            <div className="stack" style={{ gap: 7 }}>
              {(network.data?.interfaces ?? []).map((item) => (
                <div className="row tiny" key={item.interface}>
                  <span className="mono grow">{item.interface}</span>
                  <span className="faint">{bytes(item.rx)} in</span>
                  <span className="faint">{bytes(item.tx)} out</span>
                </div>
              ))}
            </div>
            <div className="divider" />
            <dl className="kv">
              <dt>Hostname</dt><dd>{info.data?.platform.hostname ?? "—"}</dd>
              <dt>Kernel</dt><dd>{info.data?.platform.kernel ?? "—"}</dd>
              <dt>Architecture</dt><dd>{info.data?.platform.machine ?? "—"}</dd>
              <dt>Platform</dt><dd>{info.data?.platform.os_name ?? "—"}</dd>
            </dl>
          </div>
        </div>
      </section>
    </div>
  );
}

function HistoryChart({ points }: { points: HistoryPoint[] }) {
  const width = 760;
  const height = 168;
  const padding = { top: 12, right: 10, bottom: 18, left: 30 };
  const innerW = width - padding.left - padding.right;
  const innerH = height - padding.top - padding.bottom;

  if (points.length < 2) {
    return <div className="empty" style={{ height: 168 }}><Spinner size={16} /><span>Collecting samples…</span></div>;
  }

  const cpu = points.map((point) => point.cpu_pct ?? 0);
  const mem = points.map((point) => (point.mem_total ? ((point.mem_used ?? 0) / point.mem_total) * 100 : 0));
  const x = (index: number) => padding.left + (index / Math.max(1, points.length - 1)) * innerW;
  const y = (value: number) => padding.top + innerH - (Math.min(100, Math.max(0, value)) / 100) * innerH;
  const line = (values: number[]) => values.map((value, index) => `${index === 0 ? "M" : "L"}${x(index).toFixed(1)},${y(value).toFixed(1)}`).join(" ");
  const area = `${line(cpu)} L${x(cpu.length - 1).toFixed(1)},${padding.top + innerH} L${padding.left},${padding.top + innerH} Z`;

  return (
    <svg className="chart" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label="CPU and memory history">
      <defs>
        <linearGradient id="sparkFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--accent)" stopOpacity=".26" />
          <stop offset="1" stopColor="var(--accent)" stopOpacity="0" />
        </linearGradient>
      </defs>
      {[0, 25, 50, 75, 100].map((value) => (
        <g key={value}>
          <line className="grid-line" x1={padding.left} x2={width - padding.right} y1={y(value)} y2={y(value)} />
          <text className="axis-label" x={4} y={y(value) + 3}>{value}%</text>
        </g>
      ))}
      <path className="area" d={area} />
      <path d={line(cpu)} fill="none" stroke="var(--accent)" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
      <path d={line(mem)} fill="none" stroke="var(--accent-2)" strokeWidth="1.4" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />
      <text className="axis-label" x={padding.left} y={height - 4}>{timeOnly(points[0].ts)}</text>
      <text className="axis-label" x={width - padding.right} y={height - 4} textAnchor="end">{timeOnly(points[points.length - 1].ts)}</text>
    </svg>
  );
}
