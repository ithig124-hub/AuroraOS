/** Shared vocabulary for the command centre.

 * The five areas are a fixed part of Aurora's model, so their labels and icons
 * live here rather than being fetched before a filter can be drawn. Everything
 * that changes — counts, projects, tasks — still comes from the API. There is
 * no sample content in this file, only names.
 */

import type { IconName } from "../components/Icon";

export type Tone = "ok" | "warn" | "danger" | "info" | "accent" | "neutral";

export const AREAS: { id: string; label: string; note: string; icon: IconName }[] = [
  { id: "school", label: "School", note: "Coursework, revision and deadlines", icon: "book" },
  { id: "engineering", label: "Engineering", note: "Builds, repairs and systems", icon: "flask" },
  { id: "personal", label: "Personal", note: "Everything outside the other four", icon: "user" },
  { id: "basketball", label: "Basketball", note: "Training, games and recovery", icon: "ball" },
  { id: "music", label: "Music", note: "Practice, writing and recording", icon: "music" },
];

export const PROJECT_STATUSES: { id: string; label: string }[] = [
  { id: "planning", label: "Planning" },
  { id: "active", label: "Active" },
  { id: "paused", label: "Paused" },
  { id: "done", label: "Done" },
  { id: "archived", label: "Archived" },
];

export const IDEA_STATUSES: { id: string; label: string }[] = [
  { id: "seed", label: "Seed" },
  { id: "growing", label: "Growing" },
  { id: "parked", label: "Parked" },
  { id: "shipped", label: "Shipped" },
];

export const TIMELINE_KINDS = ["note", "project", "milestone", "task", "idea", "reminder", "session", "system"];

export const CAPTURE_KINDS: { id: string; label: string; icon: IconName }[] = [
  { id: "task", label: "Task", icon: "checkSquare" },
  { id: "note", label: "Note", icon: "book" },
  { id: "idea", label: "Idea", icon: "lightbulb" },
  { id: "reminder", label: "Reminder", icon: "clock" },
  { id: "timeline", label: "Timeline", icon: "history" },
];

export function areaLabel(id: string): string {
  return AREAS.find((area) => area.id === id)?.label ?? (id ? id : "");
}

export function areaNote(id: string): string {
  return AREAS.find((area) => area.id === id)?.note ?? "";
}

export function areaIcon(id: string): IconName {
  return AREAS.find((area) => area.id === id)?.icon ?? "layers";
}

export function statusTone(status: string): Tone {
  if (status === "done" || status === "shipped") return "ok";
  if (status === "active" || status === "growing") return "accent";
  if (status === "planning" || status === "seed") return "info";
  if (status === "paused" || status === "parked") return "warn";
  return "neutral";
}

export function priorityTone(priority: string): Tone {
  if (priority === "high") return "danger";
  if (priority === "low") return "neutral";
  return "info";
}

export function kindIcon(kind: string): IconName {
  if (kind === "project") return "project";
  if (kind === "milestone") return "checkSquare";
  if (kind === "task") return "check";
  if (kind === "idea") return "lightbulb";
  if (kind === "reminder") return "clock";
  if (kind === "session") return "timer";
  if (kind === "system") return "cpu";
  return "edit";
}

export function kindLabel(kind: string): string {
  return kind ? kind.charAt(0).toUpperCase() + kind.slice(1) : "Note";
}

/** A YYYY-MM-DD string as a short local date, without inventing a time. */
export function shortDay(day: string | null | undefined): string {
  if (!day) return "No date";
  const [year, month, date] = day.split("-").map(Number);
  if (!year || !month || !date) return day;
  return new Date(year, month - 1, date).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

/** "Today", "Tomorrow", or a short date — never a precise clock time. */
export function relativeDay(day: string | null | undefined): string {
  if (!day) return "No date";
  const today = new Date();
  const [year, month, date] = day.split("-").map(Number);
  if (!year || !month || !date) return day;
  const target = new Date(year, month - 1, date);
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const diff = Math.round((target.getTime() - start.getTime()) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  if (diff === -1) return "Yesterday";
  if (diff < 0 && diff > -7) return `${Math.abs(diff)} days ago`;
  if (diff > 1 && diff < 7) return `In ${diff} days`;
  return shortDay(day);
}

/** The `?a=b` part of the hash route, which pages use for deep links. */
export function hashQuery(): URLSearchParams {
  const query = window.location.hash.split("?")[1] ?? "";
  return new URLSearchParams(query);
}

export function localDayKey(iso: string): string {
  const date = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export function dayHeading(key: string): string {
  const [year, month, date] = key.split("-").map(Number);
  if (!year || !month || !date) return key;
  return new Date(year, month - 1, date).toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

export function timeOf(iso: string): string {
  const date = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}
