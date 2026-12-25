import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Icon, type IconName } from "./Icon";
import { clamp } from "../lib/format";

/* ---------------- toasts ---------------- */

type ToastKind = "success" | "error" | "info";
type Toast = { id: number; kind: ToastKind; title: string; body?: string };

const ToastContext = createContext<{
  push: (kind: ToastKind, title: string, body?: string) => void;
} | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const counter = useRef(0);

  const push = useCallback((kind: ToastKind, title: string, body?: string) => {
    const id = ++counter.current;
    setItems((current) => [...current.slice(-4), { id, kind, title, body }]);
    window.setTimeout(() => {
      setItems((current) => current.filter((item) => item.id !== id));
    }, kind === "error" ? 7000 : 4200);
  }, []);

  const value = useMemo(() => ({ push }), [push]);
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toast-stack" role="status" aria-live="polite">
        {items.map((item) => (
          <div key={item.id} className={`toast ${item.kind}`}>
            <span className="ico">
              <Icon name={item.kind === "success" ? "check" : item.kind === "error" ? "alert" : "info"} size={17} />
            </span>
            <div className="grow">
              <strong>{item.title}</strong>
              {item.body ? <span>{item.body}</span> : null}
            </div>
            <button
              onClick={() => setItems((current) => current.filter((entry) => entry.id !== item.id))}
              aria-label="Dismiss notification"
            >
              <Icon name="x" size={14} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const context = useContext(ToastContext);
  if (!context) throw new Error("useToast must be used inside ToastProvider");
  return context.push;
}

/* ---------------- modal ---------------- */

export function Modal({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide,
  icon,
}: {
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  icon?: IconName;
}) {
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    const focusTarget = panel.current?.querySelector<HTMLElement>(
      "input, select, textarea, button:not(.modal-close)",
    );
    focusTarget?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title} ref={panel}>
        <div className="modal-head">
          {icon ? <Icon name={icon} size={19} /> : null}
          <div className="grow">
            <h2>{title}</h2>
            {subtitle ? <p className="tiny faint">{subtitle}</p> : null}
          </div>
          <button className="icon-btn modal-close" onClick={onClose} aria-label="Close dialog">
            <Icon name="x" size={18} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-foot">{footer}</div> : null}
      </div>
    </div>
  );
}

/* ---------------- small pieces ---------------- */

export function Badge({
  tone = "neutral",
  children,
  dot = false,
  title,
}: {
  tone?: "neutral" | "ok" | "warn" | "danger" | "info" | "accent";
  children: ReactNode;
  dot?: boolean;
  title?: string;
}) {
  return (
    <span className={`badge ${tone === "neutral" ? "" : `badge-${tone}`}`} title={title}>
      {dot ? <span className="dot" /> : null}
      {children}
    </span>
  );
}

export function Bar({ value, tone = "accent", label }: { value: number | null; tone?: "accent" | "warn" | "danger"; label: string }) {
  const width = value === null ? 0 : clamp(value, 0, 100);
  return (
    <div className={`bar ${tone === "warn" ? "warn" : tone === "danger" ? "danger" : ""}`} role="progressbar" aria-label={label} aria-valuenow={Math.round(width)} aria-valuemin={0} aria-valuemax={100}>
      <i style={{ width: `${width}%` }} />
    </div>
  );
}

export function Ring({ value, size = 64, label }: { value: number | null; size?: number; label?: string }) {
  const stroke = 5;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const ratio = value === null ? 0 : clamp(value, 0, 100) / 100;
  return (
    <div className="dial" style={{ width: size, height: size }}>
      <svg width={size} height={size} style={{ transform: "rotate(-90deg)" }} aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="var(--line-strong)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="var(--accent)"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - ratio)}
          style={{ transition: "stroke-dashoffset .6s var(--ease)" }}
        />
      </svg>
      <div className="txt">
        <b>{value === null ? "—" : `${Math.round(value)}%`}</b>
        {label ? <span>{label}</span> : null}
      </div>
    </div>
  );
}

export function Sparkline({
  values,
  height = 34,
  tone = "var(--accent)",
  fill = true,
}: {
  values: (number | null)[];
  height?: number;
  tone?: string;
  fill?: boolean;
}) {
  const points = values.map((v) => (v === null || Number.isNaN(v) ? 0 : v));
  const width = 120;
  const max = Math.max(...points, 1);
  const min = Math.min(...points, 0);
  const span = max - min || 1;
  const step = points.length > 1 ? width / (points.length - 1) : width;
  const coords = points.map((value, index) => {
    const x = index * step;
    const y = height - ((value - min) / span) * (height - 4) - 2;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  if (!coords.length) return null;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} preserveAspectRatio="none" aria-hidden="true" className="spark">
      {fill ? (
        <polygon
          points={`0,${height} ${coords.join(" ")} ${width},${height}`}
          fill={tone}
          opacity="0.09"
        />
      ) : null}
      <polyline points={coords.join(" ")} fill="none" stroke={tone} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Empty({
  icon,
  title,
  children,
  action,
}: {
  icon: IconName;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <div className="icon"><Icon name={icon} size={22} /></div>
      <strong>{title}</strong>
      {children ? <p>{children}</p> : null}
      {action}
    </div>
  );
}

export function Callout({
  tone = "info",
  title,
  children,
}: {
  tone?: "info" | "warn" | "danger";
  title?: string;
  children: ReactNode;
}) {
  return (
    <div className={`callout ${tone === "info" ? "" : tone}`}>
      <Icon name={tone === "info" ? "info" : "alert"} size={17} />
      <div>
        {title ? <strong>{title}</strong> : null}
        {children}
      </div>
    </div>
  );
}

export function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <label className="switch" title={label} data-disabled={disabled ? "on" : undefined}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        aria-label={label}
      />
      <span />
    </label>
  );
}

export function Spinner({ size = 15 }: { size?: number }) {
  return <Icon name="refresh" size={size} className="spin" />;
}

export function Skeleton({ height = 16, width = "100%" }: { height?: number; width?: number | string }) {
  return (
    <div
      aria-hidden="true"
      style={{
        height,
        width,
        borderRadius: 6,
        background: "linear-gradient(90deg, var(--line), var(--line-strong), var(--line))",
        backgroundSize: "200% 100%",
        animation: "shimmer 1.6s linear infinite",
        opacity: 0.5,
      }}
    />
  );
}
