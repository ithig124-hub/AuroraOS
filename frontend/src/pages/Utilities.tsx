import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import qrcode from "qrcode-generator";
import { Icon, type IconName } from "../components/Icon";
import { Badge, Callout, Empty, Switch, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { chime, desktopNotify, requestNotifications } from "../lib/attention";
import { bytes, rate } from "../lib/format";
import { useApi } from "../lib/hooks";
import { useLocalState } from "../lib/local";

/* ------------------------------------------------------------------ *
 * Arithmetic, parsed rather than evaluated
 * ------------------------------------------------------------------ */

const SYMBOLS: Record<string, string> = { "×": "*", "÷": "/", "−": "-" };

function tokenize(input: string): string[] {
  const text = Array.from(input).map((character) => SYMBOLS[character] ?? character).join("");
  const tokens: string[] = [];
  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    if (/\s/.test(character)) continue;
    if (/[0-9.]/.test(character)) {
      let number = character;
      while (index + 1 < text.length && /[0-9.]/.test(text[index + 1])) {
        number += text[(index += 1)];
      }
      tokens.push(number);
      continue;
    }
    if ("+-*/%()".includes(character)) {
      tokens.push(character);
      continue;
    }
    throw new Error(`“${character}” is not something Aurora can work out`);
  }
  return tokens;
}

function evaluate(input: string): number {
  const tokens = tokenize(input);
  let position = 0;
  const peek = () => tokens[position];
  const take = () => tokens[position++];

  function atom(): number {
    const token = take();
    if (token === "(") {
      const value = sum();
      if (take() !== ")") throw new Error("A bracket is not closed");
      return value;
    }
    if (token === undefined) throw new Error("The sum is incomplete");
    const value = Number(token);
    if (!Number.isFinite(value)) throw new Error("That is not a number");
    return value;
  }

  function unary(): number {
    if (peek() === "-") {
      take();
      return -unary();
    }
    if (peek() === "+") {
      take();
      return unary();
    }
    return atom();
  }

  function product(): number {
    let value = unary();
    while (peek() === "*" || peek() === "/" || peek() === "%") {
      const operator = take();
      const right = unary();
      if ((operator === "/" || operator === "%") && right === 0) throw new Error("Cannot divide by zero");
      value = operator === "*" ? value * right : operator === "/" ? value / right : value % right;
    }
    return value;
  }

  function sum(): number {
    let value = product();
    while (peek() === "+" || peek() === "-") {
      const operator = take();
      const right = product();
      value = operator === "+" ? value + right : value - right;
    }
    return value;
  }

  const result = sum();
  if (position !== tokens.length) throw new Error("There is more to read after the sum");
  if (!Number.isFinite(result)) throw new Error("The result is too large to show");
  return result;
}

function formatNumber(value: number): string {
  const rounded = Number(value.toPrecision(12));
  return String(rounded);
}

/* ------------------------------------------------------------------ *
 * Calculator
 * ------------------------------------------------------------------ */

type CalcEntry = { id: string; expression: string; result: string };

const KEY_ROWS: { label: string; value: string; tone?: "accent" }[][] = [
  [{ label: "C", value: "clear" }, { label: "(", value: "(" }, { label: ")", value: ")" }, { label: "÷", value: "/" }],
  [{ label: "7", value: "7" }, { label: "8", value: "8" }, { label: "9", value: "9" }, { label: "×", value: "*" }],
  [{ label: "4", value: "4" }, { label: "5", value: "5" }, { label: "6", value: "6" }, { label: "−", value: "-" }],
  [{ label: "1", value: "1" }, { label: "2", value: "2" }, { label: "3", value: "3" }, { label: "+", value: "+" }],
  [{ label: "0", value: "0" }, { label: ".", value: "." }, { label: "%", value: "%" }, { label: "=", value: "equals", tone: "accent" }],
];

function Calculator() {
  const toast = useToast();
  const [expression, setExpression] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const [history, setHistory] = useLocalState<CalcEntry[]>("aurora.calc.history", []);
  const field = useRef<HTMLInputElement>(null);

  // A live preview under the sum: it makes a typo obvious before pressing =.
  const preview = useMemo(() => {
    if (!expression.trim()) return "";
    try {
      return formatNumber(evaluate(expression));
    } catch {
      return "";
    }
  }, [expression]);

  const commit = useCallback(() => {
    const text = expression.trim();
    if (!text) return;
    try {
      const shown = formatNumber(evaluate(text));
      setResult(shown);
      setExpression(shown);
      setHistory((current) =>
        [
          { id: `${Date.now()}`, expression: text, result: shown },
          ...current.filter((entry) => entry.expression !== text || entry.result !== shown),
        ].slice(0, 12),
      );
    } catch (error) {
      setResult(null);
      toast("error", "That sum cannot be worked out", error instanceof Error ? error.message : "Check the expression.");
    }
  }, [expression, setHistory, toast]);

  function press(value: string) {
    if (value === "clear") {
      setExpression("");
      setResult(null);
      field.current?.focus();
      return;
    }
    if (value === "equals") {
      commit();
      return;
    }
    setExpression((current) => current + value);
    field.current?.focus();
  }

  return (
    <div className="util-split">
      <section className="glass panel">
        <div className="calc-display">
          <input
            ref={field}
            value={expression}
            onChange={(event) => setExpression(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === "=") {
                event.preventDefault();
                commit();
              }
              if (event.key === "Escape") {
                setExpression("");
                setResult(null);
              }
            }}
            placeholder="0"
            aria-label="Calculation"
            inputMode="text"
            spellCheck={false}
            autoComplete="off"
          />
          <span className="calc-preview mono" aria-live="polite">
            {result && result === expression ? `= ${result}` : preview ? `= ${preview}` : " "}
          </span>
        </div>
        <div className="calc-keys">
          {KEY_ROWS.flat().map((key) => (
            <button
              key={key.label}
              className={`calc-key ${key.tone === "accent" ? "accent" : ""}`}
              onClick={() => press(key.value)}
              aria-label={key.label === "C" ? "Clear" : key.label === "=" ? "Equals" : key.label}
            >
              {key.label}
            </button>
          ))}
        </div>
        <p className="tiny faint">Press Enter to work it out. The keypad and the keyboard are the same sum.</p>
      </section>

      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">Kept in this browser</span>
            <h2>History</h2>
          </div>
          <button className="link-btn" onClick={() => setHistory([])} disabled={!history.length}>
            Clear
          </button>
        </div>
        {!history.length ? (
          <Empty icon="history" title="Nothing worked out yet">
            Finished sums appear here. They stay in this browser and are never sent anywhere.
          </Empty>
        ) : (
          <div className="list">
            {history.map((entry) => (
              <button key={entry.id} className="list-item calc-history" onClick={() => setExpression(entry.result)}>
                <span className="ico"><Icon name="calculator" size={15} /></span>
                <div className="meta grow">
                  <strong className="mono">{entry.result}</strong>
                  <span className="mono truncate">{entry.expression}</span>
                </div>
              </button>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Stopwatch and countdown
 * ------------------------------------------------------------------ */

function clock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 100) / 10);
  const minutes = Math.floor(total / 60);
  const seconds = Math.floor(total % 60);
  const tenths = Math.round((total - Math.floor(total)) * 10);
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${tenths}`;
}

function Stopwatch() {
  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const carried = useRef(0);
  const startedAt = useRef(0);

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      setElapsed(carried.current + (performance.now() - startedAt.current));
    }, 97);
    return () => window.clearInterval(timer);
  }, [running]);

  function start() {
    startedAt.current = performance.now();
    setRunning(true);
  }

  function pause() {
    carried.current = elapsed;
    setRunning(false);
  }

  function reset() {
    carried.current = 0;
    setElapsed(0);
    setRunning(false);
  }

  return (
    <section className="glass panel">
      <div className="card-head">
        <div>
          <span className="label">Counts up</span>
          <h2>Stopwatch</h2>
        </div>
        <Badge tone={running ? "ok" : "neutral"} dot>{running ? "running" : "stopped"}</Badge>
      </div>
      <div className="clock-face mono" aria-live="off">{clock(elapsed)}</div>
      <div className="row wrap" style={{ gap: 8 }}>
        <button className="btn btn-primary" onClick={running ? pause : start}>
          <Icon name={running ? "stop" : "play"} size={15} /> {running ? "Pause" : elapsed ? "Resume" : "Start"}
        </button>
        <button className="btn" onClick={reset} disabled={!elapsed && !running}>
          <Icon name="refresh" size={15} /> Reset
        </button>
      </div>
    </section>
  );
}

function Countdown() {
  const toast = useToast();
  const [minutes, setMinutes] = useLocalState<number>("aurora.timer.minutes", 5);
  const [remaining, setRemaining] = useState(minutes * 60_000);
  const [running, setRunning] = useState(false);
  const endsAt = useRef(0);

  useEffect(() => {
    if (!running) setRemaining(minutes * 60_000);
  }, [minutes, running]);

  useEffect(() => {
    if (!running) return;
    const tick = () => {
      const left = endsAt.current - Date.now();
      if (left <= 0) {
        setRunning(false);
        setRemaining(0);
        chime("done");
        desktopNotify("Timer finished", `${minutes} minutes are up.`);
        toast("success", "Timer finished", `${minutes} minutes are up.`);
        return;
      }
      setRemaining(left);
    };
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [running, minutes, toast]);

  async function start() {
    await requestNotifications();
    endsAt.current = Date.now() + Math.max(10_000, remaining);
    setRunning(true);
  }

  return (
    <section className="glass panel">
      <div className="card-head">
        <div>
          <span className="label">Counts down</span>
          <h2>Timer</h2>
        </div>
        <Badge tone={running ? "info" : "neutral"} dot>{running ? "counting" : "ready"}</Badge>
      </div>
      <div className="clock-face mono" aria-live="polite">{clock(remaining)}</div>
      <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
        <label className="field" style={{ maxWidth: 140 }}>
          <span>Minutes</span>
          <input
            type="number"
            min={1}
            max={600}
            value={minutes}
            disabled={running}
            onChange={(event) => {
              const next = Math.max(1, Math.min(600, Number(event.target.value) || 1));
              setMinutes(next);
            }}
          />
        </label>
        <button className="btn btn-primary" onClick={() => void start()} disabled={running}>
          <Icon name="play" size={15} /> Start
        </button>
        <button
          className="btn"
          onClick={() => {
            setRunning(false);
            setRemaining(minutes * 60_000);
          }}
        >
          <Icon name="refresh" size={15} /> Reset
        </button>
      </div>
      <p className="tiny faint">
        Aurora asks the browser for permission to notify you once, the first time you start a timer. Nothing is scheduled on the device:
        the countdown lives in this tab.
      </p>
    </section>
  );
}

function Timer() {
  return (
    <div className="util-split">
      <Stopwatch />
      <Countdown />
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Calendar
 * ------------------------------------------------------------------ */

type CalendarEvent = { id: string; title: string };
type CalendarStore = Record<string, CalendarEvent[]>;

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function Calendar() {
  const today = useMemo(() => new Date(), []);
  const [cursor, setCursor] = useState(() => new Date(today.getFullYear(), today.getMonth(), 1));
  const [selected, setSelected] = useState(() => dayKey(today));
  const [store, setStore] = useLocalState<CalendarStore>("aurora.calendar", {});
  const [title, setTitle] = useState("");

  const cells = useMemo(() => {
    const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
    const days = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate();
    // Monday-first, the way the rest of Aurora's dates read.
    const lead = (first.getDay() + 6) % 7;
    const items: (Date | null)[] = Array.from({ length: lead }, () => null);
    for (let day = 1; day <= days; day += 1) items.push(new Date(cursor.getFullYear(), cursor.getMonth(), day));
    while (items.length % 7 !== 0) items.push(null);
    return items;
  }, [cursor]);

  const events = store[selected] ?? [];

  function addEvent() {
    const text = title.trim();
    if (!text) return;
    setStore((current) => ({
      ...current,
      [selected]: [...(current[selected] ?? []), { id: `${Date.now()}`, title: text }],
    }));
    setTitle("");
  }

  function removeEvent(id: string) {
    setStore((current) => ({
      ...current,
      [selected]: (current[selected] ?? []).filter((event) => event.id !== id),
    }));
  }

  return (
    <div className="util-split">
      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">{cursor.toLocaleDateString(undefined, { year: "numeric" })}</span>
            <h2>{cursor.toLocaleDateString(undefined, { month: "long" })}</h2>
          </div>
          <div className="row" style={{ gap: 4 }}>
            <button className="icon-btn" aria-label="Previous month" onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() - 1, 1))}>
              <Icon name="chevronLeft" size={17} />
            </button>
            <button className="btn btn-sm" onClick={() => { setCursor(new Date(today.getFullYear(), today.getMonth(), 1)); setSelected(dayKey(today)); }}>
              Today
            </button>
            <button className="icon-btn" aria-label="Next month" onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1))}>
              <Icon name="chevronRight" size={17} />
            </button>
          </div>
        </div>

        <div className="cal-grid" role="grid" aria-label="Calendar">
          {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((label) => (
            <span key={label} className="cal-week" role="columnheader">{label}</span>
          ))}
          {cells.map((date, index) => {
            if (!date) return <span key={`blank-${index}`} className="cal-cell blank" aria-hidden="true" />;
            const key = dayKey(date);
            const isToday = key === dayKey(today);
            const count = (store[key] ?? []).length;
            return (
              <button
                key={key}
                className={`cal-cell ${key === selected ? "selected" : ""} ${isToday ? "today" : ""}`}
                onClick={() => setSelected(key)}
                aria-pressed={key === selected}
                aria-label={`${date.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}${count ? `, ${count} event${count === 1 ? "" : "s"}` : ""}`}
              >
                <span>{date.getDate()}</span>
                {count ? <i className="cal-dot" aria-hidden="true" /> : null}
              </button>
            );
          })}
        </div>
      </section>

      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">Selected day</span>
            <h2>{new Date(`${selected}T12:00:00`).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</h2>
          </div>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <input
            value={title}
            maxLength={120}
            placeholder="e.g. Back up the drives"
            aria-label="Event title"
            onChange={(event) => setTitle(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") addEvent();
            }}
          />
          <button className="btn btn-primary" onClick={addEvent} disabled={!title.trim()}>
            <Icon name="plus" size={15} /> Add
          </button>
        </div>

        {!events.length ? (
          <Empty icon="calendar" title="Nothing on this day">
            Events are notes for yourself, kept in this browser. Aurora does not sync them anywhere.
          </Empty>
        ) : (
          <div className="list" style={{ marginTop: 10 }}>
            {events.map((event) => (
              <div key={event.id} className="list-item">
                <span className="ico"><Icon name="calendar" size={15} /></span>
                <div className="meta grow">
                  <strong style={{ whiteSpace: "normal" }}>{event.title}</strong>
                </div>
                <button className="icon-btn" aria-label={`Delete ${event.title}`} onClick={() => removeEvent(event.id)}>
                  <Icon name="trash" size={15} />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Unit converter
 * ------------------------------------------------------------------ */

type Unit = { id: string; label: string; factor: number };

const CONVERSIONS: { id: string; label: string; units: Unit[] }[] = [
  {
    id: "distance",
    label: "Distance",
    units: [
      { id: "mm", label: "Millimetres", factor: 0.001 },
      { id: "cm", label: "Centimetres", factor: 0.01 },
      { id: "m", label: "Metres", factor: 1 },
      { id: "km", label: "Kilometres", factor: 1000 },
      { id: "in", label: "Inches", factor: 0.0254 },
      { id: "ft", label: "Feet", factor: 0.3048 },
      { id: "yd", label: "Yards", factor: 0.9144 },
      { id: "mi", label: "Miles", factor: 1609.344 },
      { id: "nmi", label: "Nautical miles", factor: 1852 },
    ],
  },
  {
    id: "mass",
    label: "Mass",
    units: [
      { id: "mg", label: "Milligrams", factor: 0.000001 },
      { id: "g", label: "Grams", factor: 0.001 },
      { id: "kg", label: "Kilograms", factor: 1 },
      { id: "t", label: "Tonnes", factor: 1000 },
      { id: "oz", label: "Ounces", factor: 0.028349523125 },
      { id: "lb", label: "Pounds", factor: 0.45359237 },
      { id: "st", label: "Stone", factor: 6.35029318 },
    ],
  },
  {
    id: "volume",
    label: "Volume",
    units: [
      { id: "ml", label: "Millilitres", factor: 0.001 },
      { id: "l", label: "Litres", factor: 1 },
      { id: "m3", label: "Cubic metres", factor: 1000 },
      { id: "floz", label: "Fluid ounces (US)", factor: 0.0295735295625 },
      { id: "cup", label: "Cups (US)", factor: 0.2365882365 },
      { id: "pt", label: "Pints (US)", factor: 0.473176473 },
      { id: "qt", label: "Quarts (US)", factor: 0.946352946 },
      { id: "gal", label: "Gallons (US)", factor: 3.785411784 },
    ],
  },
  {
    id: "data",
    label: "Digital storage",
    units: [
      { id: "b", label: "Bits", factor: 0.125 },
      { id: "B", label: "Bytes", factor: 1 },
      { id: "KB", label: "Kilobytes (1000)", factor: 1000 },
      { id: "MB", label: "Megabytes (1000)", factor: 1e6 },
      { id: "GB", label: "Gigabytes (1000)", factor: 1e9 },
      { id: "TB", label: "Terabytes (1000)", factor: 1e12 },
      { id: "KiB", label: "Kibibytes (1024)", factor: 1024 },
      { id: "MiB", label: "Mebibytes (1024)", factor: 1024 ** 2 },
      { id: "GiB", label: "Gibibytes (1024)", factor: 1024 ** 3 },
      { id: "TiB", label: "Tebibytes (1024)", factor: 1024 ** 4 },
    ],
  },
];

const TEMPERATURES = [
  { id: "c", label: "Celsius" },
  { id: "f", label: "Fahrenheit" },
  { id: "k", label: "Kelvin" },
];

function toCelsius(value: number, unit: string): number {
  if (unit === "f") return (value - 32) / 1.8;
  if (unit === "k") return value - 273.15;
  return value;
}

function fromCelsius(value: number, unit: string): number {
  if (unit === "f") return value * 1.8 + 32;
  if (unit === "k") return value + 273.15;
  return value;
}

function Converter() {
  const first = CONVERSIONS[0];
  const [category, setCategory] = useState(first.id);
  const [from, setFrom] = useState("m");
  const [to, setTo] = useState("ft");
  const [amount, setAmount] = useState("1");

  const group = CONVERSIONS.find((entry) => entry.id === category) ?? first;
  const temperature = category === "temperature";
  const units = temperature ? TEMPERATURES.map((entry) => ({ ...entry, factor: 1 })) : group.units;

  // Changing category resets the pair to something sensible rather than leaving
  // a unit that does not belong to the new table.
  function chooseCategory(id: string) {
    setCategory(id);
    const next = CONVERSIONS.find((entry) => entry.id === id) ?? first;
    setFrom(next.units[0].id);
    setTo(next.units[Math.min(3, next.units.length - 1)].id);
    if (id === "temperature") {
      setFrom("c");
      setTo("f");
    }
  }

  const result = useMemo(() => {
    const value = Number(amount);
    if (!Number.isFinite(value)) return null;
    if (temperature) return fromCelsius(toCelsius(value, from), to);
    const fromUnit = units.find((unit) => unit.id === from);
    const toUnit = units.find((unit) => unit.id === to);
    if (!fromUnit || !toUnit) return null;
    return (value * fromUnit.factor) / toUnit.factor;
  }, [amount, from, to, units, temperature]);

  return (
    <section className="glass panel">
      <div className="chip-row">
        {[...CONVERSIONS.map((entry) => ({ id: entry.id, label: entry.label })), { id: "temperature", label: "Temperature" }].map((entry) => (
          <button
            key={entry.id}
            className={`chip ${category === entry.id ? "active" : ""}`}
            onClick={() => chooseCategory(entry.id)}
            aria-pressed={category === entry.id}
          >
            {entry.label}
          </button>
        ))}
      </div>

      <div className="convert-grid">
        <label className="field">
          <span>From</span>
          <input
            type="number"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
            aria-label="Amount"
          />
          <select value={from} onChange={(event) => setFrom(event.target.value)} aria-label="From unit">
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>{unit.label}</option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>To</span>
          <div className="convert-out mono" aria-live="polite">
            {result === null ? "—" : formatNumber(result)}
          </div>
          <select value={to} onChange={(event) => setTo(event.target.value)} aria-label="To unit">
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>{unit.label}</option>
            ))}
          </select>
        </label>
      </div>
      <p className="tiny faint">
        Digital storage offers both conventions on purpose: a drive sold as 1 TB holds 1000 GB, while Aurora counts in GiB. Both are shown so the
        difference is never a mystery.
      </p>
    </section>
  );
}

/* ------------------------------------------------------------------ *
 * QR codes
 * ------------------------------------------------------------------ */

function QrCode() {
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const element = canvas.current;
    const context = element?.getContext("2d");
    if (!element || !context) return;
    if (!text.trim()) {
      setError("");
      element.width = 0;
      element.height = 0;
      return;
    }
    try {
      const code = qrcode(0, "M");
      code.addData(text);
      code.make();
      const count = code.getModuleCount();
      const quiet = 4;
      const cell = Math.max(2, Math.floor(288 / (count + quiet * 2)));
      const total = (count + quiet * 2) * cell;
      element.width = total;
      element.height = total;
      context.fillStyle = "#ffffff";
      context.fillRect(0, 0, total, total);
      context.fillStyle = "#000000";
      for (let row = 0; row < count; row += 1) {
        for (let column = 0; column < count; column += 1) {
          if (code.isDark(row, column)) {
            context.fillRect((column + quiet) * cell, (row + quiet) * cell, cell, cell);
          }
        }
      }
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "That text is too long for one QR code.");
    }
  }, [text]);

  function download() {
    if (!canvas.current || !text.trim() || error) return;
    const link = document.createElement("a");
    link.download = "aurora-qr.png";
    link.href = canvas.current.toDataURL("image/png");
    link.click();
  }

  return (
    <div className="util-split">
      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">Made here</span>
            <h2>QR code</h2>
          </div>
          <Badge tone="neutral">no network</Badge>
        </div>
        <label className="field">
          <span>Text or link</span>
          <textarea
            value={text}
            rows={5}
            maxLength={1200}
            placeholder="https://…"
            onChange={(event) => setText(event.target.value)}
            aria-describedby={error ? "qr-error" : undefined}
          />
        </label>
        {error ? <Callout tone="warn" title="That code cannot be made">{error}</Callout> : null}
        <div className="row" style={{ gap: 8 }}>
          <button className="btn btn-primary" onClick={download} disabled={!text.trim() || Boolean(error)}>
            <Icon name="download" size={15} /> Download PNG
          </button>
          <span className="tiny faint">{text.trim() ? `${text.trim().length} characters` : "Nothing to encode yet"}</span>
        </div>
      </section>

      <section className="glass panel qr-preview">
        <canvas ref={canvas} role="img" aria-label={text.trim() ? `QR code for ${text.slice(0, 60)}` : "No QR code yet"} />
        {!text.trim() ? <p className="muted small">The code appears here as you type.</p> : null}
        <p className="tiny faint">
          Error correction is level M, which survives a fingerprint or a crease. The image is drawn on this device; nothing is uploaded to make it.
        </p>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Clipboard history
 * ------------------------------------------------------------------ */

type Clip = { id: string; text: string; at: string };

function ClipboardHistory() {
  const toast = useToast();
  const [clips, setClips] = useLocalState<Clip[]>("aurora.clips", []);
  const [enabled, setEnabled] = useLocalState<boolean>("aurora.clips.enabled", true);
  const [manual, setManual] = useState("");

  function keep(text: string) {
    const value = text.trim();
    if (!value) return false;
    setClips((current) => [{ id: `${Date.now()}`, text: value, at: new Date().toISOString() }, ...current.filter((clip) => clip.text !== value)].slice(0, 30));
    return true;
  }

  async function capture() {
    try {
      const text = await navigator.clipboard.readText();
      if (keep(text)) toast("success", "Saved from the clipboard");
      else toast("info", "The clipboard is empty");
    } catch {
      toast(
        "error",
        "This browser would not read the clipboard",
        "Browsers only allow that on a direct click, and some refuse it entirely. Paste the text below and save it that way.",
      );
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast("success", "Copied");
    } catch {
      toast("error", "The clipboard could not be written", "Select the text and copy it with the keyboard.");
    }
  }

  return (
    <div className="util-split">
      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">On this device</span>
            <h2>Clipboard</h2>
          </div>
          <Switch checked={enabled} onChange={setEnabled} label="Keep clipboard entries" />
        </div>

        {!enabled ? (
          <Callout tone="info" title="Clipboard history is off">
            Nothing is being kept. Switch it back on whenever you want the last few copies again.
          </Callout>
        ) : (
          <>
            <div className="row wrap" style={{ gap: 8 }}>
              <button className="btn btn-primary" onClick={() => void capture()}>
                <Icon name="copy" size={15} /> Save what is copied now
              </button>
              <button className="btn" onClick={() => setClips([])} disabled={!clips.length}>
                <Icon name="trash" size={15} /> Clear history
              </button>
            </div>
            <div className="row" style={{ gap: 8, marginTop: 10 }}>
              <textarea
                value={manual}
                rows={3}
                placeholder="…or paste text here and save it"
                aria-label="Text to save"
                onChange={(event) => setManual(event.target.value)}
              />
              <button
                className="btn"
                onClick={() => {
                  if (keep(manual)) {
                    setManual("");
                    toast("success", "Saved");
                  }
                }}
                disabled={!manual.trim()}
              >
                Save
              </button>
            </div>
            <p className="tiny faint" style={{ marginTop: 8 }}>
              Entries are readable by anyone who opens this browser on this device, and they are lost if you clear site data. Network tabs and
              password managers keep their own Clipboards; Aurora only keeps what you save here.
            </p>
          </>
        )}
      </section>

      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">Recent</span>
            <h2>{clips.length} saved</h2>
          </div>
        </div>
        {!clips.length ? (
          <Empty icon="copy" title="Nothing saved yet">
            Aurora cannot watch the clipboard in the background: browsers do not allow it. Save an entry with the button, or paste text in
            yourself.
          </Empty>
        ) : (
          <div className="list">
            {clips.map((clip) => (
              <div key={clip.id} className="list-item clip-row">
                <div className="meta grow">
                  <strong className="mono clip-text">{clip.text}</strong>
                  <span>{new Date(clip.at).toLocaleString()}</span>
                </div>
                <button className="icon-btn" aria-label="Copy this entry" onClick={() => void copy(clip.text)}>
                  <Icon name="copy" size={15} />
                </button>
                <button className="icon-btn" aria-label="Forget this entry" onClick={() => setClips((current) => current.filter((entry) => entry.id !== clip.id))}>
                  <Icon name="trash" size={15} />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Network information
 * ------------------------------------------------------------------ */

type NetworkReport = {
  addresses: { interface: string; family: string; address: string; netmask: string }[];
  interfaces: { interface: string; rx: number; tx: number; errors: number; drops: number }[];
  hostname: string;
};

function NetworkInfo() {
  const toast = useToast();
  const network = useApi<NetworkReport>("/system/network", { poll: 20000 });
  const summary = useApi<{ metrics: { sample: { net_rx: number; net_tx: number } | null } }>("/system/summary", { poll: 5000 });
  const [latency, setLatency] = useState<number | null>(null);
  const [testing, setTesting] = useState(false);

  const addresses = (network.data?.addresses ?? []).filter(
    (item) => item.family === "AF_INET" || item.family === "AF_INET6",
  );

  async function measure() {
    setTesting(true);
    const samples: number[] = [];
    try {
      for (let index = 0; index < 5; index += 1) {
        const started = performance.now();
        await api("/status");
        samples.push(performance.now() - started);
      }
      setLatency(samples.reduce((total, value) => total + value, 0) / samples.length);
    } catch (error) {
      toast("error", "The check could not finish", error instanceof ApiError ? error.message : "Unexpected error.");
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className="util-split">
      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">This device</span>
            <h2>{network.data?.hostname ?? "Aurora"}</h2>
          </div>
          <Badge tone={addresses.length ? "ok" : "warn"} dot>{addresses.length ? "reachable" : "no address"}</Badge>
        </div>

        {!addresses.length ? (
          <Empty icon="wifi" title="No addresses reported">
            The interfaces may still be coming up. {network.error?.message ?? ""}
          </Empty>
        ) : (
          <div className="list">
            {addresses.map((item) => (
              <div key={`${item.interface}-${item.address}`} className="list-item">
                <span className="ico"><Icon name="globe" size={15} /></span>
                <div className="meta grow">
                  <strong className="mono">{item.address}</strong>
                  <span>{item.interface} · {item.family.replace("AF_INET6", "IPv6").replace("AF_INET", "IPv4")} · mask {item.netmask}</span>
                </div>
              </div>
            ))}
          </div>
        )}

        <dl className="kv" style={{ marginTop: 12 }}>
          <div><dt>Download</dt><dd className="mono">{rate(summary.data?.metrics.sample?.net_rx ?? null)}</dd></div>
          <div><dt>Upload</dt><dd className="mono">{rate(summary.data?.metrics.sample?.net_tx ?? null)}</dd></div>
          <div><dt>Interfaces</dt><dd className="mono">{network.data?.interfaces.length ?? 0}</dd></div>
        </dl>
        <p className="tiny faint">Rates are for the whole device, counted by the kernel. Loopback traffic is included, so a local copy shows up here too.</p>
      </section>

      <section className="glass panel">
        <div className="card-head">
          <div>
            <span className="label">Diagnostics</span>
            <h2>Connection check</h2>
          </div>
        </div>
        <p className="small muted">
          Measures how long this browser takes to reach Aurora itself. It is a check of the local link and the service, not an internet speed
          test: Aurora never fetches a file from outside your network to measure it.
        </p>
        <div className="row wrap" style={{ gap: 8, marginTop: 10 }}>
          <button className="btn btn-primary" onClick={() => void measure()} disabled={testing}>
            <Icon name="refresh" size={15} className={testing ? "spin" : undefined} /> Run the check
          </button>
          <span className="mono">{latency === null ? "—" : `${latency.toFixed(0)} ms round trip`}</span>
        </div>

        <div className="list" style={{ marginTop: 12 }}>
          {(network.data?.interfaces ?? []).map((item) => (
            <div key={item.interface} className="list-item">
              <span className="ico"><Icon name="layers" size={15} /></span>
              <div className="meta grow">
                <strong className="mono">{item.interface}</strong>
                <span>{bytes(item.rx)} received · {bytes(item.tx)} sent{item.errors ? ` · ${item.errors} errors` : ""}{item.drops ? ` · ${item.drops} drops` : ""}</span>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Page
 * ------------------------------------------------------------------ */

const TABS: { id: string; label: string; icon: IconName }[] = [
  { id: "calculator", label: "Calculator", icon: "calculator" },
  { id: "timer", label: "Stopwatch & timer", icon: "timer" },
  { id: "calendar", label: "Calendar", icon: "calendar" },
  { id: "convert", label: "Converter", icon: "convert" },
  { id: "qr", label: "QR code", icon: "qr" },
  { id: "clipboard", label: "Clipboard", icon: "copy" },
  { id: "network", label: "Network", icon: "wifi" },
];

export function Utilities() {
  const [tab, setTab] = useState("calculator");
  const current = TABS.find((entry) => entry.id === tab) ?? TABS[0];

  return (
    <div className="page utilities-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal · Utilities</p>
          <h1>Everyday tools</h1>
          <p>Small tools that open on demand. Nothing here runs in the background, and nothing leaves the device.</p>
        </div>
        <div className="page-actions">
          <Badge tone="neutral">{current.label}</Badge>
        </div>
      </div>

      <div className="range-tabs" role="tablist" aria-label="Utilities">
        {TABS.map((entry) => (
          <button
            key={entry.id}
            role="tab"
            aria-selected={tab === entry.id}
            className={tab === entry.id ? "active" : ""}
            onClick={() => setTab(entry.id)}
          >
            <Icon name={entry.icon} size={15} /> {entry.label}
          </button>
        ))}
      </div>

      {tab === "calculator" ? <Calculator /> : null}
      {tab === "timer" ? <Timer /> : null}
      {tab === "calendar" ? <Calendar /> : null}
      {tab === "convert" ? <Converter /> : null}
      {tab === "qr" ? <QrCode /> : null}
      {tab === "clipboard" ? <ClipboardHistory /> : null}
      {tab === "network" ? <NetworkInfo /> : null}
    </div>
  );
}
