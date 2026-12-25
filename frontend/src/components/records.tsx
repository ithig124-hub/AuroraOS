import { useState } from "react";
import { Icon } from "./Icon";
import { Badge, Callout, Empty, Spinner, useToast } from "./ui";
import { Confirm } from "./command";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";

/**
 * The shared surface for Aurora's personal modules.
 *
 * Five modules store the same kind of thing — dated rows the owner types in —
 * so they share one list, one form and one delete confirmation rather than
 * five drifting copies. What differs is declared by the module: its fields,
 * which one is the headline, which one is a date. Nothing here invents a row:
 * every panel starts empty and says so.
 */

export type RecordField = {
  name: string;
  label: string;
  kind?: "text" | "int" | "date" | "choice";
  required?: boolean;
  max_length?: number;
  choices?: readonly string[];
  /** Options that come from another module instead of a fixed list. */
  choicesFrom?: { path: string; valueKey: string; labelKey: string };
  placeholder?: string;
};

export type RecordSpec = {
  key: string;
  label: string;
  path: string;
  fields: RecordField[];
  primary: string;
  detail?: string;
  date?: string;
  emptyHint: string;
  /** Narrow which stored records this panel shows. Never invents any. */
  filter?: (record: StoredRecord) => boolean;
};

export type StoredRecord = {
  id: string;
  created_at: string;
  [key: string]: string | number;
};

function display(record: StoredRecord, field: string): string {
  const value = record[field];
  if (value === undefined || value === null || value === "") return "";
  return String(value);
}

export function RecordsPanel({ spec, onChanged }: { spec: RecordSpec; onChanged?: () => void }) {
  const toast = useToast();
  const list = useApi<{ items: StoredRecord[]; count: number }>(spec.path);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [removing, setRemoving] = useState<StoredRecord | null>(null);

  function set(name: string, value: string) {
    setDraft((current) => ({ ...current, [name]: value }));
  }

  async function create() {
    const body: Record<string, string | number> = {};
    for (const field of spec.fields) {
      const raw = (draft[field.name] ?? "").trim();
      if (!raw) continue;
      body[field.name] = field.kind === "int" ? Number(raw) : raw;
    }
    const missing = spec.fields.find((field) => field.required && !(field.name in body));
    if (missing) return;
    setSaving(true);
    try {
      await api(spec.path, { method: "POST", body });
      toast("success", `${spec.label} saved`, display({ id: "", created_at: "" }, spec.primary));
      setDraft({});
      await list.reload(true);
      onChanged?.();
    } catch (err) {
      toast("error", "Not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

  const items = (list.data?.items ?? []).filter(spec.filter ?? (() => true));
  const ready = spec.fields
    .filter((field) => field.required)
    .every((field) => (draft[field.name] ?? "").trim().length > 0);

  return (
    <section className="glass panel capture">
      <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
        {spec.fields.map((field) => (
          <label key={field.name} className="small" style={{ display: "grid", gap: 4 }}>
            <span className="tiny faint">
              {field.label}
              {field.required ? " *" : ""}
            </span>
            {field.choicesFrom ? (
              <DynamicSelect
                field={field}
                value={draft[field.name] ?? ""}
                onChange={(next) => set(field.name, next)}
              />
            ) : field.kind === "choice" ? (
              <select
                value={draft[field.name] ?? field.choices?.[0] ?? ""}
                aria-label={field.label}
                onChange={(event) => set(field.name, event.target.value)}
              >
                {(field.choices ?? []).map((choice) => (
                  <option key={choice} value={choice}>
                    {choice}
                  </option>
                ))}
              </select>
            ) : (
              <input
                type={field.kind === "date" ? "date" : field.kind === "int" ? "number" : "text"}
                value={draft[field.name] ?? ""}
                maxLength={field.max_length}
                placeholder={field.placeholder ?? ""}
                aria-label={field.label}
                onChange={(event) => set(field.name, event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void create();
                  }
                }}
              />
            )}
          </label>
        ))}
        <button className="btn btn-primary btn-sm" onClick={() => void create()} disabled={saving || !ready}>
          {saving ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Add
        </button>
      </div>

      {list.error ? (
        <Callout tone="danger" title={`${spec.label} records are not reachable`}>
          {list.error.message}
        </Callout>
      ) : null}

      {list.loading && !items.length ? (
        <div className="row" style={{ gap: 10, alignItems: "center", padding: 12 }}>
          <Spinner /> <span className="small muted">Reading…</span>
        </div>
      ) : !items.length ? (
        <Empty icon="archive" title={`No ${spec.label.toLowerCase()} records yet`}>
          {spec.emptyHint}
        </Empty>
      ) : (
        <div className="timeline-feed">
          {items.map((record) => (
            <div className="tl-item" key={record.id}>
              <span className="tl-ico">
                <Icon name="file" size={14} />
              </span>
              <div className="tl-body">
                <div className="tl-head">
                  <strong>{display(record, spec.primary)}</strong>
                  {spec.date ? <span className="tiny faint">{display(record, spec.date)}</span> : null}
                </div>
                {spec.detail && display(record, spec.detail) ? (
                  <p className="small muted">{display(record, spec.detail)}</p>
                ) : null}
              </div>
              <button
                className="icon-btn"
                aria-label={`Delete ${display(record, spec.primary)}`}
                onClick={() => setRemoving(record)}
              >
                <Icon name="trash" size={14} />
              </button>
            </div>
          ))}
        </div>
      )}

      {removing ? (
        <Confirm
          title={`Delete “${display(removing, spec.primary)}”?`}
          body={`This removes the ${spec.label.toLowerCase()} from this device for good. Nothing else is touched.`}
          confirmLabel={`Delete ${spec.label.toLowerCase()}`}
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`${spec.path}/${removing.id}`, { method: "DELETE" });
            setRemoving(null);
            await list.reload(true);
            onChanged?.();
          }}
        />
      ) : null}
    </section>
  );
}

function DynamicSelect({
  field,
  value,
  onChange,
}: {
  field: RecordField;
  value: string;
  onChange: (value: string) => void;
}) {
  const source = field.choicesFrom!;
  const list = useApi<{ items: Record<string, string>[] }>(source.path);
  const options = list.data?.items ?? [];
  return (
    <select
      value={value}
      aria-label={field.label}
      onChange={(event) => onChange(event.target.value)}
      disabled={list.loading && !options.length}
    >
      <option value="">{field.placeholder ?? "None"}</option>
      {options.map((option) => (
        <option key={String(option[source.valueKey])} value={String(option[source.valueKey])}>
          {String(option[source.labelKey])}
        </option>
      ))}
    </select>
  );
}

export function RecordsTabs({
  specs,
  onChanged,
}: {
  specs: RecordSpec[];
  onChanged?: () => void;
}) {
  const [active, setActive] = useState(specs[0]?.key ?? "");
  const spec = specs.find((entry) => entry.key === active) ?? specs[0];
  return (
    <>
      <div className="chip-row" role="tablist" aria-label="Record type">
        {specs.map((entry) => (
          <button
            key={entry.key}
            role="tab"
            aria-selected={entry.key === spec?.key}
            className={`chip ${entry.key === spec?.key ? "active" : ""}`}
            onClick={() => setActive(entry.key)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      {spec ? <RecordsPanel spec={spec} onChanged={onChanged} /> : null}
    </>
  );
}

export function PageFrame({
  eyebrow,
  title,
  lede,
  badge,
  children,
}: {
  eyebrow: string;
  title: string;
  lede: string;
  badge?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">{eyebrow}</p>
          <h1>{title}</h1>
          <p className="page-lede">{lede}</p>
        </div>
        {badge ? <Badge tone="neutral">{badge}</Badge> : null}
      </div>
      {children}
    </div>
  );
}
