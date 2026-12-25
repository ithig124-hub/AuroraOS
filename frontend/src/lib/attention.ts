/** Getting the person's attention without a server or a remote service.
 *
 * A finished focus session or timer should be noticeable while the person is
 * reading something else. A desktop notification is used when the browser
 * allows it; otherwise the in-app toast is the only signal (the caller shows
 * it). The chime is synthesised with Web Audio — no audio file to download and
 * nothing to cache.
 */

export async function requestNotifications(): Promise<boolean> {
  if (typeof Notification === "undefined") return false;
  if (Notification.permission === "granted") return true;
  if (Notification.permission === "denied") return false;
  try {
    return (await Notification.requestPermission()) === "granted";
  } catch {
    return false;
  }
}

export function desktopNotify(title: string, body: string): void {
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  try {
    new Notification(title, { body, tag: "aurora", silent: true });
  } catch {
    /* some browsers only allow this from a service worker; the toast remains */
  }
}

type Tone = { frequency: number; start: number; length: number };

/** Two soft notes: a fifth up for "done", a fifth down for "rest is over". */
export function chime(kind: "done" | "rest" = "done"): void {
  const AudioContextClass = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioContextClass) return;
  try {
    const context = new AudioContextClass();
    const notes: Tone[] =
      kind === "done"
        ? [
            { frequency: 523.25, start: 0, length: 0.5 },
            { frequency: 783.99, start: 0.18, length: 0.7 },
          ]
        : [
            { frequency: 659.25, start: 0, length: 0.45 },
            { frequency: 440, start: 0.18, length: 0.7 },
          ];
    for (const note of notes) {
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = note.frequency;
      const start = context.currentTime + note.start;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.12, start + 0.04);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + note.length);
      oscillator.connect(gain).connect(context.destination);
      oscillator.start(start);
      oscillator.stop(start + note.length + 0.05);
    }
    window.setTimeout(() => void context.close(), 2000);
  } catch {
    /* audio is optional */
  }
}
