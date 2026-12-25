import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { useToast } from "../components/ui";

/**
 * Aether — the owner's startpage — as a tab inside Aurora's shell.
 *
 * Aether is a separate build with its own styles, globals and browser storage
 * keys, so it is framed here rather than reimplemented. Aurora serves it from
 * /aether/ with a policy of its own (see backend/aurora_api/app.py).
 *
 * The sandbox names the capabilities the startpage uses — scripts, same-origin
 * storage for its settings, popups for its bookmarks, downloads, modals — and
 * withholds the rest. It is a statement of what this frame may do rather than a
 * security boundary: `allow-scripts` with `allow-same-origin` leaves the frame
 * as trusted as Aurora's own page, which is what the owner's own startpage is.
 *
 * Three things the host does to the framed build, all of them about the frame
 * rather than the startpage: it hides the music widget, it grants the frame the
 * fullscreen permission it asks for itself, and it can hand the startpage the
 * whole screen.
 */

/**
 * The startpage's now-playing widget is fed by a content script in its browser
 * extension, which reads whatever is playing in *another tab*. Embedded in
 * Aurora there is no other tab and no script, so the widget can only ever sit
 * empty showing nothing; the host hides it and the rail button that toggles it
 * instead of leaving a dead control in the frame. Every other widget, and the
 * startpage's own visibility settings for them, are left alone — this is a
 * style in the framed document, not a change to the build.
 *
 * The style has to reach the frame's <head> before Aether's bundle boots,
 * because that bundle is what draws the widget; the frame's load event fires
 * only after it has already done so.
 */
const EMBED_STYLE_ID = "aurora-aether-embed";
const EMBED_CSS = `
[data-widget-id="music"],
[data-testid="rail-music"] { display: none !important; }
`;

/** Write the host's adjustments into a framed startpage document, once. */
function adjustEmbeddedAether(doc: Document) {
  if (doc.getElementById(EMBED_STYLE_ID)) return;
  const style = doc.createElement("style");
  style.id = EMBED_STYLE_ID;
  style.textContent = EMBED_CSS;
  (doc.head ?? doc.documentElement)?.append(style);
}

/** Which element owns the screen right now: none, the stage, or the frame. */
type Fullscreen = "none" | "stage" | "frame";

export function Start() {
  const stage = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const push = useToast();
  const [fullscreen, setFullscreen] = useState<Fullscreen>("none");

  useEffect(() => {
    const node = frame.current;
    if (!node) return;
    // The frame reports about:blank until the navigation to /aether/ commits —
    // that document is about to be thrown away, so styling it would do
    // nothing. Poll for the real one, then write once.
    const deadline = performance.now() + 10_000;
    let raf = 0;
    const tick = () => {
      const doc = node.contentDocument;
      if (doc && doc.location.href !== "about:blank") {
        adjustEmbeddedAether(doc);
        if (doc.getElementById(EMBED_STYLE_ID)) return;
      }
      if (performance.now() < deadline) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    // A reload of the frame is a fresh document and needs the style again.
    const onLoad = () => {
      const doc = node.contentDocument;
      if (doc) adjustEmbeddedAether(doc);
    };
    node.addEventListener("load", onLoad);
    return () => {
      cancelAnimationFrame(raf);
      node.removeEventListener("load", onLoad);
    };
  }, []);

  // Two elements can be the fullscreen one: the stage, when Aurora asks for the
  // screen on the startpage's behalf, and the frame, when the startpage asks for
  // itself with its own button. Both count, so the header button offers the way
  // back out in either case instead of claiming nothing is fullscreen.
  useEffect(() => {
    const sync = () => {
      const element = document.fullscreenElement;
      setFullscreen(element === stage.current ? "stage" : element === frame.current ? "frame" : "none");
    };
    document.addEventListener("fullscreenchange", sync);
    sync();
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);

  const toggleFullscreen = useCallback(async () => {
    const element = stage.current;
    if (!element) return;
    try {
      if (document.fullscreenElement) {
        // Covers both cases above: leaving the frame's fullscreen and leaving
        // the stage's are the same call.
        await document.exitFullscreen();
        return;
      }
      // navigationUI: "hide" is the part that actually drops the browser's tab
      // strip and address bar. Left at its default, a browser may keep them,
      // which is what "full screen" used to look like: Aurora's chrome gone,
      // the browser's still there over the top of it.
      await element.requestFullscreen({ navigationUI: "hide" });
    } catch {
      // The browser decides: a framing policy or a denied permission lands
      // here, and the page must not look as though it went full screen.
      push(
        "error",
        "Full screen was refused",
        "This browser declined the request. F11 gives the whole window instead."
      );
    }
  }, [push]);

  const reload = useCallback(() => {
    // Same-origin frame, so its own document can be reloaded directly; keeping
    // the element means its settings, which live in this browser, survive.
    try {
      frame.current?.contentWindow?.location.reload();
    } catch {
      if (frame.current) frame.current.src = "/aether/";
    }
  }, []);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Live</p>
          <h1>Aether</h1>
          <p>
            The startpage, running inside Aurora. It keeps its settings in this
            browser and reaches the internet for its fonts, wallpapers and
            weather; open /aether/ directly to use it as a browser start page.
            Full screen hands it the whole display — the browser's own bars
            included — and Esc comes back.
          </p>
        </div>
        <div className="page-actions">
          <button className="btn" type="button" onClick={reload} title="Reload the startpage">
            <Icon name="refresh" />
            Reload
          </button>
          <a
            className="btn"
            href="/aether/"
            target="_blank"
            rel="noopener"
            title="Open the startpage in its own tab, without Aurora's shell"
          >
            <Icon name="external" />
            Open in a tab
          </a>
          <button
            className="btn"
            type="button"
            onClick={toggleFullscreen}
            aria-pressed={fullscreen !== "none"}
            title={fullscreen !== "none" ? "Leave full screen (Esc)" : "Give the startpage the whole display"}
          >
            <Icon name={fullscreen !== "none" ? "collapse" : "expand"} />
            {fullscreen !== "none" ? "Exit full screen" : "Full screen"}
          </button>
        </div>
      </div>
      <div className="aether-stage" ref={stage}>
        <iframe
          ref={frame}
          className="aether-frame"
          src="/aether/"
          title="Aether startpage"
          // allow="fullscreen" is what lets the startpage's own fullscreen
          // control work: without it the browser refuses the frame's request
          // and it stays windowed inside Aurora. The legacy allowfullscreen
          // attribute is deliberately not also set — browsers warn that `allow`
          // wins, and every browser Aurora supports reads `allow`.
          allow="fullscreen; autoplay"
          sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals"
        />
        {/* In full screen the page head is hidden with the rest of the shell,
            so the way out has to be inside the stage as well as on Esc. When
            the frame owns the screen only the frame is drawn, so the header
            button is the one that shows the state there. */}
        {fullscreen === "stage" ? (
          <button className="btn btn-sm aether-exit" type="button" onClick={toggleFullscreen}>
            <Icon name="collapse" size={15} />
            Exit full screen (Esc)
          </button>
        ) : null}
      </div>
    </div>
  );
}
