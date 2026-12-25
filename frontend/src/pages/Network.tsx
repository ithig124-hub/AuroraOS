import { useState } from "react";
import { Badge, Callout, Empty, Spinner, useToast } from "../components/ui";
import { PageFrame } from "../components/records";
import { Confirm } from "../components/command";
import { Icon } from "../components/Icon";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";

type Device = { ip: string; mac: string; interface: string; state: string; label: string };
type Network = {
  available: boolean;
  reason: string;
  devices: Device[];
  count: number;
  checked_at: string;
  note?: string;
};

type HomeService = {
  id: string;
  name: string;
  host: string;
  port: number;
  note: string;
  status: "up" | "down";
  latency_ms: number | null;
  reason: string;
};

type ServiceList = {
  items: HomeService[];
  count: number;
  up: number;
  down: number;
  checked_at: string;
  timeout_seconds: number;
  note: string;
};

function Services() {
  const toast = useToast();
  const services = useApi<ServiceList>("/services");
  const [draft, setDraft] = useState({ name: "", host: "", port: "" });
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState<HomeService | null>(null);

  const ready = draft.name.trim() !== "" && draft.host.trim() !== "" && draft.port.trim() !== "";

  async function add() {
    if (!ready) return;
    setSaving(true);
    try {
      await api("/services", {
        method: "POST",
        body: {
          name: draft.name.trim(),
          host: draft.host.trim(),
          port: Number(draft.port),
          note: "",
        },
      });
      setDraft({ name: "", host: "", port: "" });
      toast("success", "Service declared", "Aurora will probe it from now on.");
      await services.reload(true);
    } catch (err) {
      toast("error", "Not added", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

  const items = services.data?.items ?? [];

  return (
    <section className="glass panel">
      <div className="row between wrap" style={{ gap: 10, marginBottom: 10 }}>
        <div>
          <h2>Home services</h2>
          <p className="small muted">
            What this house runs, checked with one TCP connection each. Up means the port answered
            within {services.data?.timeout_seconds ?? 0.8} s — not that the service inside is healthy.
          </p>
        </div>
        <button className="btn btn-sm btn-ghost" onClick={() => void services.reload(true)}>
          <Icon name="refresh" size={13} /> Probe again
        </button>
      </div>

      {services.error ? (
        <Callout tone="danger" title="The service list is not reachable">
          {services.error.message}
        </Callout>
      ) : null}

      <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
        <label className="small" style={{ display: "grid", gap: 4 }}>
          <span className="tiny faint">Service</span>
          <input
            value={draft.name}
            aria-label="Service name"
            placeholder="Samba on the NAS"
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          />
        </label>
        <label className="small" style={{ display: "grid", gap: 4 }}>
          <span className="tiny faint">Host</span>
          <input
            value={draft.host}
            aria-label="Service host"
            placeholder="nas.local"
            onChange={(event) => setDraft({ ...draft, host: event.target.value })}
          />
        </label>
        <label className="small" style={{ display: "grid", gap: 4 }}>
          <span className="tiny faint">Port</span>
          <input
            value={draft.port}
            aria-label="Service port"
            placeholder="445"
            inputMode="numeric"
            onChange={(event) => setDraft({ ...draft, port: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void add();
              }
            }}
          />
        </label>
        <button className="btn btn-primary btn-sm" onClick={() => void add()} disabled={saving || !ready}>
          {saving ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Declare
        </button>
      </div>

      {services.loading && !items.length ? (
        <div className="row" style={{ gap: 10, alignItems: "center", padding: 12 }}>
          <Spinner /> <span className="small muted">Probing…</span>
        </div>
      ) : !items.length ? (
        <Empty icon="plug" title="No services declared yet">
          Add the things you actually run — Samba, SSH, a media server, Home Assistant — and Aurora
          will tell you which ports answer. Nothing is scanned on its own.
        </Empty>
      ) : (
        <div className="timeline-feed">
          {items.map((service) => (
            <div className="tl-item" key={service.id}>
              <span className="tl-ico">
                <Icon name="plug" size={14} />
              </span>
              <div className="tl-body">
                <div className="tl-head">
                  <strong>{service.name}</strong>
                  <Badge tone={service.status === "up" ? "ok" : "danger"}>{service.status}</Badge>
                </div>
                <div className="row wrap" style={{ gap: 8 }}>
                  <span className="task-chip">
                    {service.host}:{service.port}
                  </span>
                  {service.status === "up" ? (
                    <span className="task-chip">{service.latency_ms} ms</span>
                  ) : (
                    <span className="task-chip">{service.reason || "No answer"}</span>
                  )}
                </div>
              </div>
              <button
                className="icon-btn"
                aria-label={`Remove ${service.name}`}
                onClick={() => setRemoving(service)}
              >
                <Icon name="trash" size={14} />
              </button>
            </div>
          ))}
        </div>
      )}

      {services.data ? (
        <p className="tiny faint">
          {services.data.up} up · {services.data.down} down · checked {services.data.checked_at}.
          {" "}
          {services.data.note}
        </p>
      ) : null}

      {removing ? (
        <Confirm
          title={`Remove “${removing.name}”?`}
          body="This deletes the entry from Aurora's registry. The service itself is not touched."
          confirmLabel="Remove service"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/services/${removing.id}`, { method: "DELETE" });
            setRemoving(null);
            await services.reload(true);
          }}
        />
      ) : null}
    </section>
  );
}

export function Network() {
  const { data, error, loading, reload } = useApi<Network>("/network");

  return (
    <PageFrame
      eyebrow="Network Centre"
      title="On this network"
      lede="What this house serves, and who has spoken to it recently. Services are the ones you declare; devices come from the kernel's neighbour table. Neither is guessed."
      badge={data ? (data.available ? `${data.count} devices` : "not observable here") : "reading…"}
    >
      {error ? (
        <Callout tone="danger" title="The neighbour table is not reachable">
          {error.message}
        </Callout>
      ) : null}

      <Services />

      {loading && !data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading the neighbour table…</span>
        </div>
      ) : null}

      {data && !data.available ? (
        <section className="glass panel">
          <Callout tone="warn" title="Aurora cannot see this network from here">
            {data.reason}
          </Callout>
          <p className="tiny faint">Checked {data.checked_at}</p>
        </section>
      ) : null}

      {data && data.available ? (
        <>
          <div className="glass panel toolbar-panel">
            <span className="small muted">Checked {data.checked_at}</span>
            <span className="grow" />
            <button className="btn btn-sm btn-ghost" onClick={() => void reload()}>
              <Icon name="refresh" size={13} /> Check again
            </button>
          </div>

          {!data.devices.length ? (
            <section className="glass panel">
              <Empty icon="wifi" title="No neighbours right now">
                The table is empty, which usually means nothing on the LAN has spoken to this device
                since it booted. It does not mean the network is down.
              </Empty>
            </section>
          ) : (
            <div className="glass panel">
              <div className="timeline-feed">
                {data.devices.map((device) => (
                  <div className="tl-item" key={`${device.ip}-${device.mac || "unknown"}`}>
                    <span className="tl-ico">
                      <Icon name="wifi" size={14} />
                    </span>
                    <div className="tl-body">
                      <div className="tl-head">
                        <strong>{device.label || device.ip}</strong>
                        <Badge tone={device.state === "reachable" ? "ok" : device.state === "stale" ? "warn" : "neutral"}>
                          {device.state}
                        </Badge>
                      </div>
                      <div className="row wrap" style={{ gap: 8 }}>
                        <span className="task-chip">{device.ip}</span>
                        <span className="task-chip">{device.mac || "MAC unresolved"}</span>
                        <span className="task-chip">{device.interface}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      ) : null}

      {data?.note ? <p className="tiny faint">{data.note}</p> : null}
    </PageFrame>
  );
}
