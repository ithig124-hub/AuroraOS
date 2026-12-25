/**
 * Markdown for the Notebook.
 *
 * Content is written as markdown and rendered here, in the browser. The server
 * stores text verbatim and never renders it, so this module is the only place
 * that turns a page into HTML — and everything it produces passes through
 * DOMPurify before it reaches the DOM.
 *
 * Remote images are dropped rather than loaded. Aurora promises no outbound
 * requests (docs/DECISIONS.md), and an image in a pasted note would otherwise
 * be a request to whoever wrote it.
 */
import DOMPurify from "dompurify";
import { marked } from "marked";
import TurndownService from "turndown";

const ALLOWED = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ["style", "form", "input", "button", "iframe", "object", "embed", "script"],
  FORBID_ATTR: ["style", "srcset", "formaction", "onerror", "onload", "onclick"],
} as const;

let registered = false;

function prepare(): void {
  if (registered) return;
  registered = true;
  // Strip any image that is not embedded or same-origin: no outbound requests.
  DOMPurify.addHook("uponSanitizeAttribute", (node, data) => {
    if (data.attrName === "src" && node.nodeName === "IMG") {
      const value = String(data.attrValue ?? "");
      const local = value.startsWith("data:") || value.startsWith("/") || !/^[a-z][a-z0-9+.-]*:/i.test(value);
      if (!local) {
        data.keepAttr = false;
      }
    }
  });
}

/** [[Page]] links are turned into ordinary anchors with this prefix, which the
 *  sanitiser already allows: a page link is never an outbound request. */
export const WIKI_PREFIX = "#aurora-page:";

export const TASK_MARKER_CLASS = "aurora-task";
const WIKI = /\[\[([^\[\]\n|]{1,200})\]\]/g;
const FENCE = /^\s*(?:```|~~~)/;
/** A to-do line: `- [ ] something` or `- [x] something`. */
export const TASK_LINE = /^(\s*(?:[-*+]|\d+\.)\s+)\[([ xX])\]/;
const HEADING = /^(#{1,6})\s+(.+?)\s*#*$/;

/**
 * Walk a page's markdown line by line, skipping fenced code.
 *
 * A `- [ ]` inside a code sample is a code sample, so nothing that looks at
 * the text of a page may count it — not the rendered boxes, not the contents
 * panel.
 */
function scan<T>(source: string, visit: (line: string, index: number) => T | null): T[] {
  const found: T[] = [];
  let fenced = false;
  (source ?? "").split("\n").forEach((text, index) => {
    if (FENCE.test(text)) {
      fenced = !fenced;
      return;
    }
    if (fenced) return;
    const result = visit(text, index);
    if (result !== null) found.push(result);
  });
  return found;
}

/** The headings of a page, for the contents panel and the jump-to links. */
export function headings(source: string): { level: number; text: string }[] {
  return scan(source, (text) => {
    const match = HEADING.exec(text);
    return match ? { level: match[1].length, text: match[2].replace(/[*_`]/g, "").trim() } : null;
  });
}

/** The id a heading gets once rendered, so the contents panel can jump to it. */
export function headingId(index: number): string {
  return `aurora-h-${index}`;
}

/**
 * `[[Page title]]` → a markdown link to that page in the Notebook.
 *
 * Fenced code blocks and inline code spans are left exactly as written, with a
 * small line-based scan: `[[x]]` inside a code sample is a code sample.
 */
export function linkifyWiki(source: string): string {
  const wrap = (part: string) =>
    part.replace(WIKI, (_match, raw: string) => {
      const name = raw.trim().replace(/\s+/g, " ");
      return `[${name}](${WIKI_PREFIX}${encodeURIComponent(name)})`;
    });
  let fenced = false;
  return (source ?? "")
    .split("\n")
    .map((line) => {
      if (FENCE.test(line)) {
        fenced = !fenced;
        return line;
      }
      if (fenced) return line;
      return line
        .split(/(`+[^`]*`+)/g)
        .map((part) => (part.startsWith("`") ? part : wrap(part)))
        .join("");
    })
    .join("\n");
}

/**
 * `- [ ] text` → `- <marker>text`.
 *
 * The marker records the line it came from, which is how a tick in the
 * rendered page finds the exact line of markdown to change. It is an empty
 * span, so the rest of the line is still ordinary markdown and still parsed as
 * such. The real checkbox is built by us after sanitising (see
 * decorateRendered): free text can never smuggle a control into a page.
 */
export function markTasks(source: string): string {
  let fenced = false;
  return (source ?? "")
    .split("\n")
    .map((line, index) => {
      if (FENCE.test(line)) {
        fenced = !fenced;
        return line;
      }
      if (fenced) return line;
      const match = TASK_LINE.exec(line);
      if (!match) return line;
      const done = match[2].toLowerCase() === "x" ? "1" : "0";
      return `${match[1]}<span class="${TASK_MARKER_CLASS}" data-line="${index}" data-done="${done}"></span>${line.slice(match[0].length)}`;
    })
    .join("\n");
}

/**
 * Mark a page's links up after rendering: known titles get a page look, and a
 * title that does not exist yet is shown as a link that would create it.
 * Classes and data attributes are set on the sanitised output, never text.
 */
export function decorateWiki(html: string, known: Set<string>): string {
  if (!html.includes(WIKI_PREFIX) || typeof DOMParser === "undefined") return html;
  const doc = new DOMParser().parseFromString(`<div id="aurora-wiki-root">${html}</div>`, "text/html");
  const root = doc.getElementById("aurora-wiki-root");
  if (!root) return html;
  root.querySelectorAll<HTMLAnchorElement>(`a[href^="${WIKI_PREFIX}"]`).forEach((anchor) => {
    const href = anchor.getAttribute("href") ?? "";
    let name = href.slice(WIKI_PREFIX.length);
    try {
      name = decodeURIComponent(name);
    } catch {
      /* keep the encoded form */
    }
    const exists = known.has(name.trim().toLowerCase());
    anchor.classList.add(exists ? "wiki-link" : "wiki-missing");
    anchor.setAttribute("data-wiki", name);
    anchor.setAttribute("title", exists ? `Open “${name}”` : `“${name}” does not exist yet — click to create it`);
  });
  return root.innerHTML;
}

/** The page name behind a wiki anchor, for click handling. */
export function wikiTarget(anchor: Element): string {
  const named = anchor.getAttribute("data-wiki");
  if (named) return named.trim();
  const href = anchor.getAttribute("href") ?? "";
  if (!href.startsWith(WIKI_PREFIX)) return "";
  try {
    return decodeURIComponent(href.slice(WIKI_PREFIX.length)).trim();
  } catch {
    return href.slice(WIKI_PREFIX.length).trim();
  }
}

/**
 * Add the parts a reader can act on to sanitised HTML.
 *
 * Both of these are deliberately *after* the sanitiser, built by us rather than
 * trusted from the page: free text can never smuggle a control in this way.
 *   - to-do lines get a real checkbox, tickable in the rendered page
 *   - headings get an id, which is what the contents panel jumps to
 */
function decorateRendered(html: string): string {
  const wantsTasks = html.includes(TASK_MARKER_CLASS);
  const wantsHeadings = html.includes("<h");
  if (!wantsTasks && !wantsHeadings) return html;
  if (typeof DOMParser === "undefined") return html;
  const doc = new DOMParser().parseFromString(`<div id="aurora-root">${html}</div>`, "text/html");
  const root = doc.getElementById("aurora-root");
  if (!root) return html;
  if (wantsHeadings) {
    root.querySelectorAll("h1, h2, h3, h4, h5, h6").forEach((heading, index) => {
      heading.setAttribute("id", headingId(index));
    });
  }
  root.querySelectorAll(`span.${TASK_MARKER_CLASS}`).forEach((marker) => {
    const box = doc.createElement("input");
    box.setAttribute("type", "checkbox");
    // The markdown line this box stands for, so ticking it edits that line.
    box.setAttribute("data-line", marker.getAttribute("data-line") ?? "0");
    const done = marker.getAttribute("data-done") === "1";
    box.setAttribute("aria-label", done ? "Completed to-do — click to reopen" : "Open to-do — click to tick");
    if (done) box.setAttribute("checked", "checked");
    marker.parentNode?.replaceChild(box, marker);
  });
  return root.innerHTML;
}

/** Markdown → sanitised HTML, ready to be read and clicked. */
export function renderMarkdown(source: string): string {
  prepare();
  const markedSource = linkifyWiki(markTasks(source ?? ""));
  const html = marked.parse(markedSource, { async: false, gfm: true, breaks: false }) as string;
  const clean = DOMPurify.sanitize(html, ALLOWED as unknown as Record<string, unknown>);
  // Links open in a new tab with no referrer; internal ones stay internal.
  const linked = clean.replace(
    /<a href="(https?:[^"]*)"/g,
    '<a href="$1" target="_blank" rel="noopener noreferrer"',
  );
  return decorateRendered(linked);
}

const turndown = new TurndownService({
  headingStyle: "atx",
  hr: "---",
  bulletListMarker: "-",
  codeBlockStyle: "fenced",
  emDelimiter: "_",
  strongDelimiter: "**",
  linkStyle: "inlined",
});

// Tables have no rule in core turndown, and the default would flatten one into
// loose paragraphs — which would lose the table for anyone who opened the page
// in the rich editor. Cells are written as text, with pipes escaped.
turndown.addRule("table", {
  filter: "table",
  replacement: (_content, node) => {
    const rows = Array.from((node as HTMLElement).querySelectorAll?.("tr") ?? []);
    if (!rows.length) return "";
    const cell = (element: Element) =>
      (element.textContent ?? "").replace(/\|/g, "\\|").replace(/\s+/g, " ").trim();
    const line = (row: Element) => `| ${Array.from(row.children).map(cell).join(" | ")} |`;
    const columns = Math.max(1, rows[0].children.length);
    const under = `| ${Array.from({ length: columns }, () => "---").join(" | ")} |`;
    return `\n\n${[line(rows[0]), under, ...rows.slice(1).map(line)].join("\n")}\n\n`;
  },
});

// A to-do item written in the rich editor is a real checkbox, so it has to come
// back out as `- [ ] text` rather than as a stray bullet.
turndown.addRule("taskItem", {
  filter: (node) =>
    node.nodeName === "LI" && Boolean((node as HTMLElement).querySelector?.('input[type="checkbox"]')),
  replacement: (content, node) => {
    const box = (node as HTMLElement).querySelector?.('input[type="checkbox"]') as HTMLInputElement | null;
    const text = content.replace(/\n+/g, " ").trim();
    return `- [${box?.checked ? "x" : " "}] ${text}\n`;
  },
});

// Page links go back to [[Title]] instead of a markdown link, so the rich
// editor cannot quietly rewrite how one page references another.
turndown.addRule("wikiLink", {
  filter: (node) =>
    node.nodeName === "A" && (node.getAttribute("href") ?? "").startsWith(WIKI_PREFIX),
  replacement: (content, node) => {
    const name = (node.getAttribute("data-wiki") ?? "").trim() || content.trim();
    return name ? `[[${name}]]` : "";
  },
});

/** The rich editor's HTML → markdown, so storage stays markdown either way. */
export function htmlToMarkdown(html: string): string {
  const text = turndown.turndown(html ?? "");
  return text.replace(/\n{3,}/g, "\n\n").trim();
}

export function wordCount(markdown: string): number {
  const text = (markdown ?? "").replace(/```[\s\S]*?```/g, " ").replace(/[#*_>`~[\]()!-]+/g, " ");
  const words = text.split(/\s+/).filter(Boolean);
  return words.length;
}

/** Plain text of a page, for previews and tokens — never HTML. */
export function plainText(markdown: string): string {
  return (markdown ?? "").replace(/```[\s\S]*?```/g, " ").replace(/[#*_>`~[\]()!-]+/g, " ").replace(/\s+/g, " ").trim();
}
