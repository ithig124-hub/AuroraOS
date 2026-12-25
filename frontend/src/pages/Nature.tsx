import { useEffect, useRef, useState } from "react";
import { Icon, type IconName } from "../components/Icon";
import { Scene } from "../components/Scene";
import { LivingWorld } from "../components/LivingWorld";
import { Badge, Callout, Modal, Spinner, Switch, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { useApi } from "../lib/hooks";
import { ACCENTS, LOOKS, currentLook } from "../lib/looks";
import { ACCENT_MAP, themeVars, type AccentId, type Theme } from "../lib/themes";
import type { NaturePreferences, Wallpaper } from "../lib/types";

type NatureResponse = {
  preferences: NaturePreferences;
  presets: { id: string; name: string; note: string }[];
  wallpapers: Wallpaper[];
  storage_bytes: number;
  limits: { max_bytes: number; types: string[] };
};

type Section = "themes" | "wallpapers" | "accent" | "glass" | "layout" | "living" | "profiles";

const SECTIONS: { id: Section; label: string; icon: IconName }[] = [
  { id: "themes", label: "Themes", icon: "palette" },
  { id: "wallpapers", label: "Wallpapers", icon: "image" },
  { id: "accent", label: "Accent colours", icon: "droplet" },
  { id: "glass", label: "Glass & blur", icon: "layers" },
  { id: "layout", label: "Layout", icon: "grid" },
  { id: "living", label: "Living World", icon: "sun" },
  { id: "profiles", label: "All themes", icon: "sparkles" },
];

const DARK_LOOKS = LOOKS.filter((look) => look.mode === "dark");
const LIGHT_LOOKS = LOOKS.filter((look) => look.mode === "light");

export function Nature({ prefs, onChange }: { prefs: NaturePreferences; onChange: (values: Partial<NaturePreferences>) => Promise<void> }) {
  const toast = useToast();
  const { data, loading, reload } = useApi<NatureResponse>("/nature");
  const [section, setSection] = useState<Section>("themes");
  const [pending, setPending] = useState(prefs.look);
  const [uploading, setUploading] = useState(false);
  const [removing, setRemoving] = useState<Wallpaper | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const activeLook = currentLook(prefs);
  const pendingLook = LOOKS.find((look) => look.id === pending) ?? LOOKS[0];
  const pendingAccent = ACCENT_MAP.get(pendingLook.accent) ?? ACCENTS[0];

  // Preferences load asynchronously, so keep the highlighted card in step
  // with the applied theme without discarding an un-applied selection.
  useEffect(() => {
    if (LOOKS.some((look) => look.id === prefs.look)) setPending(prefs.look);
  }, [prefs.look]);

  async function apply(values: Partial<NaturePreferences>, note?: string) {
    try {
      await onChange(values);
      if (note) toast("success", note);
    } catch (err) {
      toast("error", "Appearance not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function upload(file: File) {
    const body = new FormData();
    body.set("file", file);
    setUploading(true);
    try {
      const result = await api<{ wallpaper: Wallpaper }>("/nature/wallpapers", { method: "POST", body });
      await apply({ wallpaper: "custom", wallpaper_custom: result.wallpaper.name }, "Wallpaper added");
      setSection("wallpapers");
      void reload(true);
    } catch (err) {
      toast("error", "Wallpaper not accepted", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setUploading(false);
    }
  }

  async function removeWallpaper() {
    if (!removing) return;
    try {
      await api(`/nature/wallpapers/${encodeURIComponent(removing.name)}`, { method: "DELETE" });
      if (prefs.wallpaper_custom === removing.name) await apply({ wallpaper: "aurora", wallpaper_custom: "" });
      setRemoving(null);
      toast("success", "Wallpaper removed");
      void reload(true);
    } catch (err) {
      toast("error", "Wallpaper not removed", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  const wallpapers = data?.wallpapers ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal</p>
          <h1>Nature Studio</h1>
          <p>
            {LOOKS.length} complete themes. A theme sets the photography, every surface, the ink, the borders
            and the type — then you can fine-tune glass, accent and radius on top.
          </p>
        </div>
        <div className="page-actions">
          <Badge tone="accent">{activeLook?.name ?? "Custom look"}</Badge>
          <button
            className="btn"
            onClick={() => {
              setPending("aurora");
              void apply(LOOKS[0].values, "Forest Aurora restored");
            }}
          >
            <Icon name="refresh" size={15} /> Reset theme
          </button>
        </div>
      </div>

      <div className="studio glass">
        <aside className="studio-rail" aria-label="Studio sections">
          {SECTIONS.map((item) => (
            <button
              key={item.id}
              className={`studio-tab ${section === item.id ? "active" : ""}`}
              onClick={() => setSection(item.id)}
              aria-pressed={section === item.id}
            >
              <Icon name={item.icon} size={17} />
              <span>{item.label}</span>
            </button>
          ))}
          <div className="studio-rail-note">
            <Icon name="sparkles" size={15} />
            <span>Preferences are stored locally in SQLite. Nothing leaves this device.</span>
          </div>
        </aside>

        <div className="studio-body">
          {section === "themes" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>Theme Selection</h2>
                  <p>Each card previews its own palette. Pick one, then fine-tune below.</p>
                </div>
                <Badge tone="info">Preview live</Badge>
              </div>

              <div className="studio-split">
                <div className="studio-main">
                  <div className="theme-groups">
                    <div>
                      <div className="theme-group-head">
                        <h3>Deep &amp; dark</h3>
                        <span className="tiny faint">{DARK_LOOKS.length} themes</span>
                      </div>
                      <div className="theme-grid">
                        {DARK_LOOKS.map((look) => (
                          <ThemeCard
                            key={look.id}
                            look={look}
                            chosen={pending === look.id}
                            onSelect={() => setPending(look.id)}
                          />
                        ))}
                      </div>
                    </div>
                    <div>
                      <div className="theme-group-head">
                        <h3>Light &amp; airy</h3>
                        <span className="tiny faint">{LIGHT_LOOKS.length} themes</span>
                      </div>
                      <div className="theme-grid">
                        {LIGHT_LOOKS.map((look) => (
                          <ThemeCard
                            key={look.id}
                            look={look}
                            chosen={pending === look.id}
                            onSelect={() => setPending(look.id)}
                          />
                        ))}
                      </div>
                    </div>
                  </div>

                  <div className="look-detail">
                    <span
                      className="look-detail-art"
                      style={themeVars(pendingLook.theme, pendingAccent.id) as React.CSSProperties}
                    />
                    <div className="grow">
                      <strong>{pendingLook.name}</strong>
                      <span>{pendingLook.note}</span>
                    </div>
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => void apply(pendingLook.values, `${pendingLook.name} applied`)}
                    >
                      <Icon name="check" size={14} /> Apply theme
                    </button>
                  </div>
                </div>

                <div className="studio-side">
                  <div className="studio-block">
                    <h3>Accent Colour</h3>
                    <div className="swatch-row">
                      {ACCENTS.map((accent) => (
                        <button
                          key={accent.id}
                          className={`swatch ${prefs.accent === accent.id ? "active" : ""}`}
                          style={{ background: `linear-gradient(135deg, ${accent.swatch[0]}, ${accent.swatch[1]})` }}
                          onClick={() => void apply({ accent: accent.id })}
                          aria-label={`${accent.name} accent`}
                          aria-pressed={prefs.accent === accent.id}
                          title={accent.name}
                        >
                          {prefs.accent === accent.id ? <Icon name="check" size={13} /> : null}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="studio-block">
                    <Slider label="Glass transparency" value={prefs.glass} min={0} max={100} onChange={(value) => void apply({ glass: value })} suffix="%" />
                    <Slider label="Blur strength" value={prefs.blur} min={0} max={100} onChange={(value) => void apply({ blur: value })} suffix="%" />
                    <Slider label="Corner radius" value={prefs.radius} min={6} max={28} onChange={(value) => void apply({ radius: value })} suffix="px" />
                  </div>

                  <Preview theme={pendingLook.theme} accent={pendingAccent.id} lookName={pendingLook.name} />
                </div>
              </div>
            </>
          ) : null}

          {section === "wallpapers" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>Wallpapers</h2>
                  <p>Both layers follow the theme until you swap the photograph. Your own images never leave this device.</p>
                </div>
                <div className="row">
                  <Badge>{wallpapers.length} uploaded</Badge>
                  <Badge tone="info">{bytes(data?.storage_bytes ?? 0)}</Badge>
                </div>
              </div>

              <div className="wall-grid">
                {LOOKS.map((look) => {
                  const chosen = prefs.look === look.id && prefs.wallpaper === look.id;
                  return (
                    <div
                      key={look.id}
                      className={`wall-tile ${chosen ? "active" : ""}`}
                      style={themeVars(look.theme, prefs.accent) as React.CSSProperties}
                    >
                      <Scene />
                      <button
                        className="wall-open"
                        onClick={() => void apply(look.values)}
                        aria-label={`Use ${look.name} wallpaper and theme`}
                      />
                      {chosen ? <span className="wall-check"><Icon name="check" size={12} /></span> : null}
                      <span className="wall-cap">{look.name}<small>{look.note}</small></span>
                    </div>
                  );
                })}
                <button className={`wall-tile ${prefs.wallpaper === "none" ? "active" : ""}`} onClick={() => void apply({ wallpaper: "none", wallpaper_custom: "" })} aria-label="Plain glass background">
                  <span className="art art-none" />
                  {prefs.wallpaper === "none" ? <span className="wall-check"><Icon name="check" size={12} /></span> : null}
                  <span className="wall-cap">Plain glass</span>
                </button>
                {wallpapers.map((wallpaper) => {
                  const chosen = prefs.wallpaper === "custom" && prefs.wallpaper_custom === wallpaper.name;
                  return (
                    <div key={wallpaper.name} className={`wall-tile ${chosen ? "active" : ""}`} style={{ padding: 0 }}>
                      <button
                        className="wall-open"
                        onClick={() => void apply({ wallpaper: "custom", wallpaper_custom: wallpaper.name })}
                        aria-label={`Use ${wallpaper.name}`}
                      >
                        <img src={wallpaper.thumb ?? wallpaper.url} alt="" />
                      </button>
                      {chosen ? <span className="wall-check"><Icon name="check" size={12} /></span> : null}
                      <span className="wall-cap">{wallpaper.name}<small>{bytes(wallpaper.size)} · {dateTime(wallpaper.added)}</small></span>
                      <button className="wall-remove" onClick={() => setRemoving(wallpaper)} aria-label={`Remove ${wallpaper.name}`}>
                        <Icon name="x" size={12} />
                      </button>
                    </div>
                  );
                })}
                <button className="wall-tile wall-upload" onClick={() => input.current?.click()} aria-label="Upload wallpaper">
                  {uploading ? <Spinner size={20} /> : (
                    <span className="stack" style={{ alignItems: "center", gap: 5 }}>
                      <Icon name="upload" size={20} />
                      Upload image
                      <small className="tiny faint">JPG, PNG, WebP, AVIF</small>
                    </span>
                  )}
                </button>
              </div>

              <input
                ref={input}
                type="file"
                accept=".jpg,.jpeg,.png,.webp,.avif,image/*"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void upload(file);
                  event.target.value = "";
                }}
              />
              <p className="tiny faint studio-footnote">
                Images are capped at {bytes(data?.limits.max_bytes ?? 12 * 1024 * 1024)}. Thumbnails keep phone dashboards small. Deleting an image removes the original and its cached thumbnail.
              </p>
            </>
          ) : null}

          {section === "accent" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>Accent Colour</h2>
                  <p>One hue family drives highlights, charts, focus rings and the active nav pill. It sits on top of any theme.</p>
                </div>
                <Badge tone="accent">{ACCENT_MAP.get(prefs.accent as AccentId)?.name ?? "Custom"}</Badge>
              </div>

              <div className="accent-grid">
                {ACCENTS.map((accent) => (
                  <button
                    key={accent.id}
                    className={`accent-card ${prefs.accent === accent.id ? "active" : ""}`}
                    onClick={() => void apply({ accent: accent.id })}
                    aria-pressed={prefs.accent === accent.id}
                  >
                    <span className="accent-swatch" style={{ background: `linear-gradient(135deg, ${accent.swatch[0]}, ${accent.swatch[1]})` }} />
                    <span className="grow">
                      <strong>{accent.name}</strong>
                      <small>{accent.id}</small>
                    </span>
                    {prefs.accent === accent.id ? <Icon name="check" size={16} /> : null}
                  </button>
                ))}
              </div>

              <div className="glass panel accent-demo">
                <div className="card-head"><div className="label">Sample</div><Badge tone="ok" dot>healthy</Badge></div>
                <div className="row wrap">
                  <button className="btn btn-primary btn-sm"><Icon name="check" size={14} /> Primary action</button>
                  <button className="btn btn-sm">Secondary</button>
                  <span className="chip active">Active chip</span>
                  <span className="chip">Quiet chip</span>
                </div>
                <div className="bar" style={{ marginTop: 14 }}><i style={{ width: "68%" }} /></div>
              </div>
            </>
          ) : null}

          {section === "glass" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>Glass &amp; Blur</h2>
                  <p>Trade translucency for legibility. Aurora keeps text contrast at every setting and in every theme.</p>
                </div>
              </div>

              <div className="studio-split">
                <div className="studio-main">
                  <div className="glass panel studio-fields">
                    <Slider label="Glass transparency" value={prefs.glass} min={0} max={100} onChange={(value) => void apply({ glass: value })} suffix="%" />
                    <Slider label="Blur strength" value={prefs.blur} min={0} max={100} onChange={(value) => void apply({ blur: value })} suffix="%" />
                    <Slider label="Corner radius" value={prefs.radius} min={6} max={28} onChange={(value) => void apply({ radius: value })} suffix="px" />
                    <div className="divider" />
                    <Slider label="Base text size" value={prefs.font_scale} min={80} max={140} step={5} onChange={(value) => void apply({ font_scale: value })} suffix="%" />
                  </div>
                  <Callout title="Readability first">
                    Glass never sits on its own: panels keep a solid tint and a border so text keeps its contrast even with blur at zero.
                  </Callout>
                </div>
                <div className="studio-side">
                  <div className="glass panel">
                    <div className="card-head"><div className="label">Preview</div><Icon name="eye" size={16} /></div>
                    <div className="surface-preview">
                      <div className="row between">
                        <strong>Vault</strong>
                        <Badge tone="ok" dot>mounted</Badge>
                      </div>
                      <p className="tiny faint">A card surface using your current glass, blur and radius settings.</p>
                      <div className="bar"><i style={{ width: "74%" }} /></div>
                    </div>
                  </div>
                </div>
              </div>
            </>
          ) : null}

          {section === "layout" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>Layout</h2>
                  <p>Shape the shell and how much motion Aurora uses.</p>
                </div>
              </div>

              <div className="glass panel">
                <div className="setting-row">
                  <div className="info"><strong>Sidebar</strong><span>Compact keeps the icons and hides labels.</span></div>
                  <div className="chip-row">
                    <button className={`chip ${prefs.sidebar === "expanded" ? "active" : ""}`} onClick={() => void apply({ sidebar: "expanded" })}>Expanded</button>
                    <button className={`chip ${prefs.sidebar === "compact" ? "active" : ""}`} onClick={() => void apply({ sidebar: "compact" })}>Compact</button>
                  </div>
                </div>
                <div className="setting-row">
                  <div className="info"><strong>Density</strong><span>Comfortable gives panels and lists more air.</span></div>
                  <div className="chip-row">
                    <button className={`chip ${prefs.density === "comfortable" ? "active" : ""}`} onClick={() => void apply({ density: "comfortable" })}>Comfortable</button>
                    <button className={`chip ${prefs.density === "compact" ? "active" : ""}`} onClick={() => void apply({ density: "compact" })}>Compact</button>
                  </div>
                </div>
                <div className="setting-row">
                  <div className="info"><strong>Ambient motion</strong><span>Short fades and soft transitions. Reduced-motion settings always win.</span></div>
                  <Switch checked={prefs.motion} onChange={(value) => void apply({ motion: value })} label="Ambient motion" />
                </div>
                <div className="setting-row">
                  <div className="info"><strong>Parallax scenery</strong><span>Adds depth with pointer movement. Off by default.</span></div>
                  <Switch checked={prefs.parallax} onChange={(value) => void apply({ parallax: value })} label="Parallax" />
                </div>
                <div className="setting-row">
                  <div className="info"><strong>24-hour clock</strong><span>Dashboard, topbar and screensaver time format.</span></div>
                  <Switch checked={prefs.clock_24h} onChange={(value) => void apply({ clock_24h: value })} label="24-hour clock" />
                </div>
                <div className="setting-row">
                  <div className="info"><strong>Idle screensaver</strong><span>Any pointer or key press wakes Aurora. Nothing is locked.</span></div>
                  <select
                    aria-label="Idle screensaver"
                    value={prefs.screensaver}
                    onChange={(event) => void apply({ screensaver: event.target.value as NaturePreferences["screensaver"] })}
                    style={{ maxWidth: 220 }}
                  >
                    <option value="off">Off</option>
                    <option value="clock">Clock after 3 minutes</option>
                    <option value="dim">Dim after 3 minutes</option>
                  </select>
                </div>
              </div>
            </>
          ) : null}

          {section === "living" ? (
            <div>
              <div className="row between wrap" style={{ gap: 12, marginBottom: 10 }}>
                <div>
                  <h2>Living World</h2>
                  <p className="small muted">
                    An ambient reading of the room: the local hour, the sun's real position when a
                    place is configured, the season when a latitude makes it knowable, and this
                    board's own load. Nothing here is a decorative animation pretending to be data.
                  </p>
                </div>
              </div>
              <LivingWorld />
            </div>
          ) : null}

          {section === "profiles" ? (
            <>
              <div className="studio-head">
                <div>
                  <h2>All themes</h2>
                  <p>One click applies the whole theme: photograph, palette, ink and type.</p>
                </div>
                <Badge>{LOOKS.length}</Badge>
              </div>

              <div className="profile-grid">
                {LOOKS.map((look) => (
                  <button
                    key={look.id}
                    className="profile-card"
                    style={themeVars(look.theme, look.accent) as React.CSSProperties}
                    onClick={() => {
                      setPending(look.id);
                      void apply(look.values, `${look.name} applied`);
                    }}
                  >
                    <span className="profile-art"><Scene /></span>
                    <span className="grow">
                      <strong>{look.name}</strong>
                      <small>{look.note}</small>
                    </span>
                    <Icon name="chevronRight" size={16} />
                  </button>
                ))}
              </div>
            </>
          ) : null}

          {loading && !data ? <div className="empty"><Spinner /><span>Loading appearance…</span></div> : null}
        </div>
      </div>

      {removing ? (
        <Modal
          title={`Remove ${removing.name}?`}
          onClose={() => setRemoving(null)}
          icon="trash"
          footer={<><button className="btn" onClick={() => setRemoving(null)}>Cancel</button><button className="btn btn-danger" onClick={() => void removeWallpaper()}>Remove wallpaper</button></>}
        >
          <p className="small muted">The uploaded image and its cached thumbnail will be deleted. If it is your current wallpaper, Aurora returns to the Forest Aurora preset.</p>
        </Modal>
      ) : null}

      {data && !data.limits.types.length ? (
        <Callout tone="warn" title="Wallpaper support is limited">Only images Aurora can decode are accepted. If Pillow is missing, thumbnails are not generated but originals still work.</Callout>
      ) : null}
    </div>
  );
}

function ThemeCard({ look, chosen, onSelect }: { look: (typeof LOOKS)[number]; chosen: boolean; onSelect: () => void }) {
  const accent = ACCENT_MAP.get(look.accent) ?? ACCENTS[0];
  return (
    <button
      type="button"
      className={`theme-card ${chosen ? "selected" : ""}`}
      style={themeVars(look.theme, look.accent) as React.CSSProperties}
      onClick={onSelect}
      aria-pressed={chosen}
      aria-label={`${look.name} theme`}
    >
      <span className="theme-shot">
        <span className="theme-mock" aria-hidden="true">
          <span className="theme-mock-side"><i /><i /><i /><i /></span>
          <span className="theme-mock-main">
            <span className="theme-mock-bar" />
            <span className="theme-mock-row"><i /><i /></span>
            <span className="theme-mock-foot" />
          </span>
        </span>
      </span>
      <span className="theme-meta">
        <span className="theme-swatch" style={{ background: `linear-gradient(135deg, ${accent.swatch[0]}, ${accent.swatch[1]})` }} />
        <span className="grow">
          <strong>{look.name}</strong>
          <small>{look.mode} · {accent.name}</small>
        </span>
      </span>
      {chosen ? <span className="theme-check"><Icon name="check" size={12} /></span> : null}
    </button>
  );
}

function Slider({
  label,
  value,
  min,
  max,
  step = 1,
  suffix,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  suffix: string;
  onChange: (value: number) => void;
}) {
  const id = `slider-${label.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  return (
    <div className="field studio-slider">
      <div className="row between">
        <label htmlFor={id}>{label}</label>
        <output htmlFor={id}>{value}{suffix}</output>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        style={{ "--fill": `${((value - min) / (max - min)) * 100}%` } as React.CSSProperties}
      />
    </div>
  );
}

function Preview({ theme, accent, lookName }: { theme: Theme; accent: string; lookName: string }) {
  return (
    <div className="studio-preview" style={themeVars(theme, accent) as React.CSSProperties}>
      <div className="preview-head">
        <span className="preview-dots" aria-hidden="true"><i /><i /><i /></span>
        <span>Live preview</span>
      </div>
      <div className="preview-window">
        <Scene className="preview-scene" />
        <div className="preview-scrim" aria-hidden="true" />
        <div className="preview-ui">
          <div className="preview-side" aria-hidden="true">
            <i /><i /><i /><i /><i />
          </div>
          <div className="preview-main">
            <b>{lookName}</b>
            <span className="preview-sub">Your data. Your control.</span>
            <div className="preview-pills" aria-hidden="true"><i /><i /><i /></div>
            <div className="preview-cards" aria-hidden="true"><i /><i /></div>
          </div>
        </div>
      </div>
    </div>
  );
}
