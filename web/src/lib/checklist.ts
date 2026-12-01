// Pure helpers for the Checklists page (also used by its tests).

export type RunKind = "on_time" | "late" | "open" | "missed";

/** Finished by the due time, finished after it, still open, or past due and never finished. */
export function runKind(run: { due_at: string; completed_at: string | null }, now: Date): RunKind {
  if (run.completed_at) return Date.parse(run.completed_at) <= Date.parse(run.due_at) ? "on_time" : "late";
  return now.getTime() < Date.parse(run.due_at) ? "open" : "missed";
}

const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]; // 0 = Monday, as the API has it

/** [0..6] -> "Every day", "Mon to Fri", "Sat and Sun", "Mon, Wed, Fri". */
export function daysLabel(days: number[]): string {
  const d = [...new Set(days)].sort((a, b) => a - b);
  if (d.length === 7) return "Every day";
  if (d.length === 5 && d[0] === 0 && d[4] === 4) return "Mon to Fri";
  if (d.length === 2 && d[0] === 5 && d[1] === 6) return "Sat and Sun";
  return d.map((i) => NAMES[i]).join(", ");
}

export const WEEKDAYS = NAMES;

/** Minutes after local midnight -> the time input's "HH:MM" plus whether it is after midnight. */
export function splitDue(minutes: number): { time: string; nextDay: boolean } {
  const m = minutes % 1440;
  const hh = String(Math.floor(m / 60)).padStart(2, "0");
  const mm = String(m % 60).padStart(2, "0");
  return { time: `${hh}:${mm}`, nextDay: minutes >= 1440 };
}

export function joinDue(time: string, nextDay: boolean): number {
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m + (nextDay ? 1440 : 0);
}

/** 1380 -> "11:00 PM", 1500 -> "1:00 AM next day". */
export function dueLabel(minutes: number): string {
  const { time, nextDay } = splitDue(minutes);
  const [h, m] = time.split(":").map(Number);
  const clock = `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
  return nextDay ? `${clock} next day` : clock;
}
