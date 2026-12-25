/**
 * Aurora's theme engine.
 *
 * A theme is more than a wallpaper: it owns the photography, the surfaces,
 * the ink, the borders, the hero treatment, the shadow colour and the type
 * pairing. Accent hues stay independent so a theme and an accent can be mixed.
 *
 * Every token is written to <html> as a CSS custom property by
 * `applyTheme(document, theme, accent)`, so there is exactly one source of
 * truth and no per-theme stylesheet to drift out of sync.
 */

export type ThemeMode = "dark" | "light";

export type AccentId =
  | "aurora"
  | "teal"
  | "sky"
  | "violet"
  | "rose"
  | "forest"
  | "stone"
  | "ember"
  | "gold"
  | "crimson"
  | "plum"
  | "ice"
  | "odyssey"
  | "silver";

type Colors = {
  bg0: string;
  bg1: string;
  ink: string;
  inkSoft: string;
  inkFaint: string;
  line: string;
  lineStrong: string;
  panel: string;
  panel2: string;
  field: string;
  hover: string;
  highlight: string;
  scrim: string;
  shadow: string;
  ok: string;
  warn: string;
  danger: string;
  info: string;
  /** Optional override for text that sits directly on the hero photograph. */
  heroInk?: string;
  heroInkSoft?: string;
};

export type Theme = {
  id: string;
  name: string;
  note: string;
  mode: ThemeMode;
  accent: AccentId;
  glass: number;
  blur: number;
  radius: number;
  /** Bundled photograph used for the scenery layer and theme thumbnails. */
  photo: string;
  /** Focal point for the wide dashboard banner. */
  heroPos: string;
  photoOpacity: number;
  photoFilter: string;
  display?: "sans" | "serif";
  colors: Colors;
};

const DARK_SEMANTICS = { ok: "#6ee7b7", warn: "#fcd34d", danger: "#fda4af", info: "#93c5fd" };
const LIGHT_SEMANTICS = { ok: "#047857", warn: "#a16207", danger: "#b91c1c", info: "#1d4ed8" };

function dark(colors: Omit<Colors, "ok" | "warn" | "danger" | "info"> & Partial<Colors>): Colors {
  return { ...DARK_SEMANTICS, ...colors };
}

function light(colors: Omit<Colors, "ok" | "warn" | "danger" | "info"> & Partial<Colors>): Colors {
  return { ...LIGHT_SEMANTICS, ...colors };
}

export const THEMES: Theme[] = [
  {
    id: "odyssey",
    name: "ODYSSEY Dark",
    note: "Near-black panels with crimson, teal and gold accents. Clear cards, big targets, no clutter.",
    mode: "dark",
    accent: "odyssey",
    glass: 78,
    blur: 40,
    radius: 16,
    photo: "/wallpapers/midnight.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.4,
    photoFilter: "brightness(0.5) saturate(1.08) blur(10px)",
    colors: dark({
      bg0: "#05060a", bg1: "#0b0d14",
      ink: "#f6f8fc", inkSoft: "#b4bdcc", inkFaint: "#7e8799",
      line: "rgba(255, 255, 255, 0.075)", lineStrong: "rgba(255, 255, 255, 0.15)",
      panel: "rgba(15, 18, 26, 0.86)", panel2: "rgba(7, 9, 14, 0.94)",
      field: "rgba(255, 255, 255, 0.045)",
      hover: "rgba(255, 255, 255, 0.065)", highlight: "rgba(255, 255, 255, 0.075)",
      scrim: "rgba(2, 3, 7, 0.72)", shadow: "rgba(0, 0, 0, 0.78)",
      ok: "#2dd4bf", warn: "#f5c451", danger: "#fb7185", info: "#5eead4",
      heroInk: "#ffffff", heroInkSoft: "#c9d2e0",
    }),
  },
  {
    id: "graphite",
    name: "Graphite Glass",
    note: "Smoked glass and white type over a softly blurred photograph — the whole desk in one floating pane.",
    mode: "dark",
    accent: "silver",
    glass: 58,
    blur: 82,
    radius: 22,
    photo: "/wallpapers/fog.jpg",
    heroPos: "center 55%",
    photoOpacity: 1,
    photoFilter: "brightness(0.62) saturate(0.95) blur(12px)",
    colors: dark({
      bg0: "#08090b", bg1: "#0f1115",
      ink: "#f4f5f7", inkSoft: "#b6bac3", inkFaint: "#858a95",
      line: "rgba(255, 255, 255, 0.08)", lineStrong: "rgba(255, 255, 255, 0.16)",
      panel: "rgba(30, 32, 38, 0.55)", panel2: "rgba(14, 16, 20, 0.72)",
      field: "rgba(255, 255, 255, 0.06)",
      hover: "rgba(255, 255, 255, 0.07)", highlight: "rgba(255, 255, 255, 0.12)",
      scrim: "rgba(4, 5, 8, 0.6)", shadow: "rgba(0, 0, 0, 0.6)",
      heroInk: "#fbfbfc", heroInkSoft: "#cdd1d8",
    }),
  },
  {
    id: "aurora",
    name: "Forest Aurora",
    note: "Deep forest greens, teal glass, cold aurora light over the ridge.",
    mode: "dark",
    accent: "aurora",
    glass: 62,
    blur: 60,
    radius: 18,
    photo: "/wallpapers/aurora.jpg",
    heroPos: "center 78%",
    photoOpacity: 0.5,
    photoFilter: "brightness(0.62) saturate(1.05)",
    colors: dark({
      bg0: "#040d0a", bg1: "#071510",
      ink: "#e9f6f0", inkSoft: "#a8c4b7", inkFaint: "#739184",
      line: "rgba(190, 242, 220, 0.10)", lineStrong: "rgba(190, 242, 220, 0.19)",
      panel: "rgba(9, 26, 21, 0.66)", panel2: "rgba(6, 19, 15, 0.84)",
      field: "rgba(4, 15, 11, 0.52)",
      hover: "rgba(255, 255, 255, 0.055)", highlight: "rgba(255, 255, 255, 0.08)",
      scrim: "rgba(2, 8, 6, 0.68)", shadow: "rgba(0, 0, 0, 0.85)",
    }),
  },
  {
    id: "midnight",
    name: "Midnight Space",
    note: "Deep blue night, violet accents, a quiet starfield above the pines.",
    mode: "dark",
    accent: "violet",
    glass: 70,
    blur: 66,
    radius: 20,
    photo: "/wallpapers/midnight.jpg",
    heroPos: "center 80%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.6) saturate(1.1)",
    colors: dark({
      bg0: "#050713", bg1: "#0a0d22",
      ink: "#ecebff", inkSoft: "#b0b3d6", inkFaint: "#7b7fa8",
      line: "rgba(196, 200, 255, 0.10)", lineStrong: "rgba(196, 200, 255, 0.20)",
      panel: "rgba(12, 15, 40, 0.66)", panel2: "rgba(8, 10, 28, 0.86)",
      field: "rgba(6, 8, 24, 0.55)",
      hover: "rgba(255, 255, 255, 0.06)", highlight: "rgba(255, 255, 255, 0.09)",
      scrim: "rgba(3, 4, 14, 0.72)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "ocean",
    name: "Ocean Glow",
    note: "Blue hour over open water, cyan highlights, calm deep surfaces.",
    mode: "dark",
    accent: "sky",
    glass: 64,
    blur: 58,
    radius: 18,
    photo: "/wallpapers/ocean.jpg",
    heroPos: "center 58%",
    photoOpacity: 0.52,
    photoFilter: "brightness(0.62) saturate(1.05)",
    colors: dark({
      bg0: "#03121b", bg1: "#062130",
      ink: "#e6f7fd", inkSoft: "#a4c9d8", inkFaint: "#6d95a6",
      line: "rgba(180, 235, 255, 0.11)", lineStrong: "rgba(180, 235, 255, 0.20)",
      panel: "rgba(6, 32, 44, 0.66)", panel2: "rgba(4, 23, 33, 0.85)",
      field: "rgba(3, 18, 26, 0.55)",
      hover: "rgba(255, 255, 255, 0.055)", highlight: "rgba(255, 255, 255, 0.08)",
      scrim: "rgba(2, 10, 16, 0.7)", shadow: "rgba(0, 0, 0, 0.85)",
    }),
  },
  {
    id: "moss",
    name: "Moss Green",
    note: "Earthy forest floor, warm accents, soft natural paper tones.",
    mode: "dark",
    accent: "forest",
    glass: 58,
    blur: 54,
    radius: 16,
    photo: "/wallpapers/moss.jpg",
    heroPos: "center 45%",
    photoOpacity: 0.48,
    photoFilter: "brightness(0.58) saturate(1.02)",
    colors: dark({
      bg0: "#060f06", bg1: "#0d1a0b",
      ink: "#eef7e6", inkSoft: "#b8cca6", inkFaint: "#8aa079",
      line: "rgba(214, 240, 180, 0.11)", lineStrong: "rgba(214, 240, 180, 0.19)",
      panel: "rgba(18, 32, 12, 0.66)", panel2: "rgba(11, 22, 8, 0.85)",
      field: "rgba(8, 16, 5, 0.52)",
      hover: "rgba(255, 255, 255, 0.05)", highlight: "rgba(255, 255, 255, 0.07)",
      scrim: "rgba(3, 7, 3, 0.7)", shadow: "rgba(0, 0, 0, 0.88)",
    }),
  },
  {
    id: "violet",
    name: "Cosmic Violet",
    note: "Purple and pink deep space, dramatic glass and a bright halo.",
    mode: "dark",
    accent: "rose",
    glass: 72,
    blur: 64,
    radius: 22,
    photo: "/wallpapers/violet.jpg",
    heroPos: "center 72%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.6) saturate(1.15)",
    colors: dark({
      bg0: "#0a040f", bg1: "#170b23",
      ink: "#f6ecff", inkSoft: "#c9b0dd", inkFaint: "#9a7cb0",
      line: "rgba(240, 200, 255, 0.12)", lineStrong: "rgba(240, 200, 255, 0.21)",
      panel: "rgba(30, 12, 45, 0.66)", panel2: "rgba(20, 7, 31, 0.86)",
      field: "rgba(14, 5, 22, 0.55)",
      hover: "rgba(255, 255, 255, 0.06)", highlight: "rgba(255, 255, 255, 0.09)",
      scrim: "rgba(6, 2, 10, 0.72)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "ember",
    name: "Ember Ridge",
    note: "Sunset over a mountain lake, burnt orange glass, warm ink.",
    mode: "dark",
    accent: "ember",
    glass: 60,
    blur: 56,
    radius: 18,
    photo: "/wallpapers/ember.jpg",
    heroPos: "center 62%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.6) saturate(1.1)",
    display: "serif",
    colors: dark({
      bg0: "#140a06", bg1: "#20120b",
      ink: "#fbeee4", inkSoft: "#d3b3a0", inkFaint: "#a88873",
      line: "rgba(255, 214, 186, 0.12)", lineStrong: "rgba(255, 214, 186, 0.22)",
      panel: "rgba(44, 24, 16, 0.66)", panel2: "rgba(28, 14, 9, 0.86)",
      field: "rgba(20, 10, 6, 0.55)",
      hover: "rgba(255, 240, 230, 0.06)", highlight: "rgba(255, 240, 230, 0.09)",
      scrim: "rgba(10, 5, 3, 0.7)", shadow: "rgba(0, 0, 0, 0.88)",
    }),
  },
  {
    id: "autumn",
    name: "Autumn Gold",
    note: "Maple red over still water, honey glass, editorial serif headings.",
    mode: "dark",
    accent: "gold",
    glass: 62,
    blur: 60,
    radius: 20,
    photo: "/wallpapers/autumn.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.58) saturate(1.12)",
    display: "serif",
    colors: dark({
      bg0: "#100b05", bg1: "#1d1409",
      ink: "#fdf3df", inkSoft: "#d8c39a", inkFaint: "#a8916b",
      line: "rgba(255, 228, 180, 0.12)", lineStrong: "rgba(255, 228, 180, 0.21)",
      panel: "rgba(40, 29, 12, 0.66)", panel2: "rgba(26, 18, 7, 0.86)",
      field: "rgba(18, 13, 5, 0.55)",
      hover: "rgba(255, 245, 225, 0.06)", highlight: "rgba(255, 245, 225, 0.09)",
      scrim: "rgba(8, 5, 2, 0.72)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "neon",
    name: "Neon Nights",
    note: "Wet asphalt, magenta signs, cyan reflective highlights.",
    mode: "dark",
    accent: "plum",
    glass: 74,
    blur: 62,
    radius: 16,
    photo: "/wallpapers/neon.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.55) saturate(1.25)",
    colors: dark({
      bg0: "#07060f", bg1: "#120a1d",
      ink: "#f4ecff", inkSoft: "#c3a8d9", inkFaint: "#8f74a8",
      line: "rgba(255, 180, 255, 0.13)", lineStrong: "rgba(255, 180, 255, 0.23)",
      panel: "rgba(24, 12, 36, 0.7)", panel2: "rgba(14, 6, 22, 0.88)",
      field: "rgba(10, 4, 16, 0.6)",
      hover: "rgba(255, 255, 255, 0.07)", highlight: "rgba(255, 255, 255, 0.1)",
      scrim: "rgba(4, 2, 9, 0.75)", shadow: "rgba(0, 0, 0, 0.92)",
      ok: "#34d399", warn: "#fbbf24", danger: "#fb7185", info: "#22d3ee",
    }),
  },
  {
    id: "reef",
    name: "Coral Reef",
    note: "Turquoise water, sunlit glass, a slow reef palette.",
    mode: "dark",
    accent: "ice",
    glass: 66,
    blur: 58,
    radius: 22,
    photo: "/wallpapers/reef.jpg",
    heroPos: "center 50%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.6) saturate(1.1)",
    colors: dark({
      bg0: "#021418", bg1: "#052a2e",
      ink: "#e4fbfa", inkSoft: "#a3cfcd", inkFaint: "#6d9a99",
      line: "rgba(190, 245, 240, 0.11)", lineStrong: "rgba(190, 245, 240, 0.21)",
      panel: "rgba(5, 38, 42, 0.66)", panel2: "rgba(3, 25, 28, 0.86)",
      field: "rgba(2, 18, 20, 0.55)",
      hover: "rgba(255, 255, 255, 0.06)", highlight: "rgba(255, 255, 255, 0.09)",
      scrim: "rgba(1, 10, 12, 0.7)", shadow: "rgba(0, 0, 0, 0.9)",
      ok: "#5eead4", warn: "#fcd34d", danger: "#fb7185", info: "#7dd3fc",
    }),
  },
  {
    id: "storm",
    name: "Storm Coast",
    note: "Slate water, sea mist, cool graphite panels and sharp edges.",
    mode: "dark",
    accent: "sky",
    glass: 68,
    blur: 64,
    radius: 14,
    photo: "/wallpapers/storm.jpg",
    heroPos: "center 45%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.55) saturate(0.9)",
    colors: dark({
      bg0: "#060a10", bg1: "#0d1620",
      ink: "#e8eff6", inkSoft: "#a9bccb", inkFaint: "#74899a",
      line: "rgba(200, 225, 245, 0.11)", lineStrong: "rgba(200, 225, 245, 0.2)",
      panel: "rgba(16, 26, 36, 0.68)", panel2: "rgba(9, 16, 23, 0.88)",
      field: "rgba(6, 12, 17, 0.58)",
      hover: "rgba(255, 255, 255, 0.06)", highlight: "rgba(255, 255, 255, 0.08)",
      scrim: "rgba(2, 5, 9, 0.74)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "winter",
    name: "Winter Peak",
    note: "Snow, starlight and cold blue shadows on a still mountain.",
    mode: "dark",
    accent: "ice",
    glass: 64,
    blur: 66,
    radius: 18,
    photo: "/wallpapers/winter.jpg",
    heroPos: "center 60%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.58) saturate(0.95)",
    colors: dark({
      bg0: "#050b12", bg1: "#0b1622",
      ink: "#eaf2fb", inkSoft: "#aec2d6", inkFaint: "#7e93a8",
      line: "rgba(205, 228, 250, 0.12)", lineStrong: "rgba(205, 228, 250, 0.21)",
      panel: "rgba(12, 24, 38, 0.66)", panel2: "rgba(7, 15, 25, 0.86)",
      field: "rgba(5, 11, 18, 0.56)",
      hover: "rgba(255, 255, 255, 0.06)", highlight: "rgba(255, 255, 255, 0.09)",
      scrim: "rgba(2, 5, 9, 0.72)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "rosedusk",
    name: "Rose Dusk",
    note: "Pink cloud light over still water, mauve glass, soft serif.",
    mode: "dark",
    accent: "rose",
    glass: 64,
    blur: 60,
    radius: 20,
    photo: "/wallpapers/rosedusk.jpg",
    heroPos: "center 58%",
    photoOpacity: 0.55,
    photoFilter: "brightness(0.58) saturate(1.1)",
    display: "serif",
    colors: dark({
      bg0: "#120811", bg1: "#1f0e1c",
      ink: "#fdeef6", inkSoft: "#d9b3c6", inkFaint: "#a9869a",
      line: "rgba(255, 205, 235, 0.12)", lineStrong: "rgba(255, 205, 235, 0.21)",
      panel: "rgba(38, 16, 32, 0.66)", panel2: "rgba(24, 9, 20, 0.86)",
      field: "rgba(17, 7, 14, 0.55)",
      hover: "rgba(255, 245, 250, 0.06)", highlight: "rgba(255, 245, 250, 0.09)",
      scrim: "rgba(9, 4, 8, 0.72)", shadow: "rgba(0, 0, 0, 0.9)",
    }),
  },
  {
    id: "mist",
    name: "Mountain Mist",
    note: "Pale grey mountains, frosted white glass, quiet light surfaces.",
    mode: "light",
    accent: "stone",
    glass: 74,
    blur: 70,
    radius: 16,
    photo: "/wallpapers/mist.jpg",
    heroPos: "center 52%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.08) saturate(0.9)",
    colors: light({
      bg0: "#dfe9e4", bg1: "#eef4f0",
      ink: "#10241c", inkSoft: "#3d5a4d", inkFaint: "#4e6a5f",
      line: "rgba(16, 45, 34, 0.12)", lineStrong: "rgba(16, 45, 34, 0.22)",
      panel: "rgba(255, 255, 255, 0.72)", panel2: "rgba(255, 255, 255, 0.86)",
      field: "rgba(255, 255, 255, 0.6)",
      hover: "rgba(16, 45, 34, 0.055)", highlight: "rgba(255, 255, 255, 0.85)",
      scrim: "rgba(20, 38, 30, 0.38)", shadow: "rgba(18, 48, 36, 0.5)",
    }),
  },
  {
    id: "dawn",
    name: "Golden Dawn",
    note: "Sunrise over farmland, warm cream glass, gold accents.",
    mode: "light",
    accent: "gold",
    glass: 70,
    blur: 62,
    radius: 18,
    photo: "/wallpapers/dawn.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.32,
    photoFilter: "brightness(1.05) saturate(1)",
    display: "serif",
    colors: light({
      bg0: "#f0e2cf", bg1: "#faf2e3",
      ink: "#2a1c10", inkSoft: "#6b523a", inkFaint: "#715a42",
      line: "rgba(70, 45, 20, 0.13)", lineStrong: "rgba(70, 45, 20, 0.24)",
      panel: "rgba(255, 251, 244, 0.75)", panel2: "rgba(255, 252, 247, 0.9)",
      field: "rgba(255, 250, 240, 0.7)",
      hover: "rgba(70, 45, 20, 0.05)", highlight: "rgba(255, 255, 255, 0.9)",
      scrim: "rgba(60, 38, 16, 0.35)", shadow: "rgba(80, 52, 20, 0.38)",
    }),
  },
  {
    id: "dune",
    name: "Desert Dune",
    note: "Rippled sand and hard sun, clay glass, warm ink.",
    mode: "light",
    accent: "ember",
    glass: 68,
    blur: 58,
    radius: 20,
    photo: "/wallpapers/dune.jpg",
    heroPos: "center 50%",
    photoOpacity: 0.34,
    photoFilter: "brightness(1.02) saturate(0.95)",
    colors: light({
      bg0: "#efe0cb", bg1: "#f8eedd",
      ink: "#2f2113", inkSoft: "#6f5636", inkFaint: "#77603f",
      line: "rgba(90, 60, 25, 0.14)", lineStrong: "rgba(90, 60, 25, 0.25)",
      panel: "rgba(252, 244, 231, 0.76)", panel2: "rgba(255, 250, 240, 0.9)",
      field: "rgba(255, 248, 236, 0.7)",
      hover: "rgba(90, 60, 25, 0.05)", highlight: "rgba(255, 255, 255, 0.88)",
      scrim: "rgba(80, 52, 22, 0.36)", shadow: "rgba(96, 62, 24, 0.4)",
    }),
  },
  {
    id: "canyon",
    name: "Canyon Red",
    note: "Terracotta rock, harsh sky, clay glass and sharp warm ink.",
    mode: "light",
    accent: "crimson",
    glass: 66,
    blur: 58,
    radius: 18,
    photo: "/wallpapers/canyon.jpg",
    heroPos: "center 60%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.02) saturate(1)",
    colors: light({
      bg0: "#edd8cb", bg1: "#f8e8de",
      ink: "#3a1f16", inkSoft: "#75503f", inkFaint: "#7d5645",
      line: "rgba(110, 55, 30, 0.14)", lineStrong: "rgba(110, 55, 30, 0.25)",
      panel: "rgba(255, 246, 240, 0.76)", panel2: "rgba(255, 250, 246, 0.9)",
      field: "rgba(255, 246, 240, 0.7)",
      hover: "rgba(110, 55, 30, 0.05)", highlight: "rgba(255, 255, 255, 0.88)",
      scrim: "rgba(90, 42, 24, 0.38)", shadow: "rgba(110, 50, 28, 0.4)",
    }),
  },
  {
    id: "meadow",
    name: "Poppy Meadow",
    note: "Wildflowers in full sun, fresh green glass, airy light.",
    mode: "light",
    accent: "forest",
    glass: 66,
    blur: 58,
    radius: 20,
    photo: "/wallpapers/meadow.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.04) saturate(1.02)",
    colors: light({
      bg0: "#e3ecd8", bg1: "#f1f7e8",
      ink: "#1d2a12", inkSoft: "#4d6335", inkFaint: "#5c6b45",
      line: "rgba(45, 70, 25, 0.13)", lineStrong: "rgba(45, 70, 25, 0.24)",
      panel: "rgba(255, 255, 250, 0.74)", panel2: "rgba(253, 255, 248, 0.9)",
      field: "rgba(255, 255, 250, 0.66)",
      hover: "rgba(45, 70, 25, 0.05)", highlight: "rgba(255, 255, 255, 0.88)",
      scrim: "rgba(40, 60, 25, 0.34)", shadow: "rgba(50, 72, 30, 0.38)",
    }),
  },
  {
    id: "lavender",
    name: "Lavender Fields",
    note: "Purple rows at dusk, lilac glass, soft violet ink.",
    mode: "light",
    accent: "plum",
    glass: 72,
    blur: 64,
    radius: 20,
    photo: "/wallpapers/lavender.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.04) saturate(1.05)",
    display: "serif",
    colors: light({
      bg0: "#e7def0", bg1: "#f3ecf9",
      ink: "#2b1b3a", inkSoft: "#5f4677", inkFaint: "#6a5382",
      line: "rgba(70, 40, 100, 0.13)", lineStrong: "rgba(70, 40, 100, 0.24)",
      panel: "rgba(255, 251, 255, 0.75)", panel2: "rgba(255, 253, 255, 0.9)",
      field: "rgba(255, 251, 255, 0.68)",
      hover: "rgba(70, 40, 100, 0.05)", highlight: "rgba(255, 255, 255, 0.9)",
      scrim: "rgba(55, 32, 78, 0.34)", shadow: "rgba(62, 38, 88, 0.38)",
    }),
  },
  {
    id: "leaves",
    name: "Fallen Leaves",
    note: "Dried maple and bokeh light, oatmeal glass, honeyed ink.",
    mode: "light",
    accent: "gold",
    glass: 68,
    blur: 62,
    radius: 22,
    photo: "/wallpapers/leaves.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.28,
    photoFilter: "brightness(1.05) saturate(1.02)",
    display: "serif",
    colors: light({
      bg0: "#eee2d2", bg1: "#f8f0e4",
      ink: "#2c1d12", inkSoft: "#6a4e39", inkFaint: "#77604a",
      line: "rgba(80, 50, 25, 0.13)", lineStrong: "rgba(80, 50, 25, 0.24)",
      panel: "rgba(255, 252, 246, 0.76)", panel2: "rgba(255, 253, 249, 0.9)",
      field: "rgba(255, 251, 244, 0.7)",
      hover: "rgba(80, 50, 25, 0.05)", highlight: "rgba(255, 255, 255, 0.9)",
      scrim: "rgba(70, 45, 22, 0.34)", shadow: "rgba(84, 54, 26, 0.38)",
    }),
  },
  {
    id: "arctic",
    name: "Arctic Still",
    note: "Snow-buried creek, glacier blue glass, crisp cold light.",
    mode: "light",
    accent: "ice",
    glass: 70,
    blur: 68,
    radius: 18,
    photo: "/wallpapers/arctic.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.06) saturate(0.95)",
    colors: light({
      bg0: "#dfe9f1", bg1: "#eef5fa",
      ink: "#14232e", inkSoft: "#43596a", inkFaint: "#506676",
      line: "rgba(20, 50, 70, 0.12)", lineStrong: "rgba(20, 50, 70, 0.23)",
      panel: "rgba(255, 255, 255, 0.74)", panel2: "rgba(252, 254, 255, 0.9)",
      field: "rgba(255, 255, 255, 0.66)",
      hover: "rgba(20, 50, 70, 0.05)", highlight: "rgba(255, 255, 255, 0.9)",
      scrim: "rgba(24, 48, 66, 0.34)", shadow: "rgba(24, 52, 72, 0.38)",
    }),
  },
  {
    id: "fog",
    name: "Misty Pines",
    note: "Fog in a beech wood, soft grey-green glass, muted stone ink.",
    mode: "light",
    accent: "forest",
    glass: 72,
    blur: 70,
    radius: 16,
    photo: "/wallpapers/fog.jpg",
    heroPos: "center 55%",
    photoOpacity: 0.3,
    photoFilter: "brightness(1.05) saturate(0.88)",
    colors: light({
      bg0: "#e2e7e3", bg1: "#f0f3f0",
      ink: "#1c2721", inkSoft: "#4b5c51", inkFaint: "#56665c",
      line: "rgba(30, 50, 40, 0.12)", lineStrong: "rgba(30, 50, 40, 0.23)",
      panel: "rgba(255, 255, 255, 0.72)", panel2: "rgba(252, 254, 252, 0.9)",
      field: "rgba(255, 255, 255, 0.62)",
      hover: "rgba(30, 50, 40, 0.05)", highlight: "rgba(255, 255, 255, 0.88)",
      scrim: "rgba(30, 44, 36, 0.32)", shadow: "rgba(32, 50, 40, 0.36)",
    }),
  },
];

export const THEME_MAP = new Map(THEMES.map((theme) => [theme.id, theme]));

export function themeFor(id: string | undefined | null): Theme | undefined {
  return id ? THEME_MAP.get(id) : undefined;
}

/* ---------- accents ---------- */

type AccentColors = { accent: string; accent2: string; accent3: string; ink: string };

export type Accent = {
  id: AccentId;
  name: string;
  swatch: [string, string];
  dark: AccentColors;
  light: AccentColors;
};

export const ACCENTS: Accent[] = [
  {
    id: "odyssey", name: "ODYSSEY crimson", swatch: ["#f43f5e", "#2dd4bf"],
    dark: { accent: "#f43f5e", accent2: "#2dd4bf", accent3: "#f5c451", ink: "#ffffff" },
    light: { accent: "#be123c", accent2: "#0f766e", accent3: "#a16207", ink: "#ffffff" },
  },
  {
    id: "aurora", name: "Aurora teal", swatch: ["#5eead4", "#34d399"],
    dark: { accent: "#5eead4", accent2: "#a78bfa", accent3: "#34d399", ink: "#04231c" },
    light: { accent: "#0f766e", accent2: "#6d28d9", accent3: "#047857", ink: "#ffffff" },
  },
  {
    id: "teal", name: "Glacier teal", swatch: ["#67e8f9", "#2dd4bf"],
    dark: { accent: "#67e8f9", accent2: "#38bdf8", accent3: "#2dd4bf", ink: "#06232a" },
    light: { accent: "#0e7490", accent2: "#0369a1", accent3: "#0f766e", ink: "#ffffff" },
  },
  {
    id: "sky", name: "Ocean blue", swatch: ["#7dd3fc", "#818cf8"],
    dark: { accent: "#7dd3fc", accent2: "#818cf8", accent3: "#38bdf8", ink: "#07202e" },
    light: { accent: "#0369a1", accent2: "#4338ca", accent3: "#0284c7", ink: "#ffffff" },
  },
  {
    id: "ice", name: "Arctic ice", swatch: ["#a5f3fc", "#67e8f9"],
    dark: { accent: "#a5f3fc", accent2: "#67e8f9", accent3: "#22d3ee", ink: "#052b33" },
    light: { accent: "#0c667f", accent2: "#075985", accent3: "#155e75", ink: "#ffffff" },
  },
  {
    id: "violet", name: "Violet", swatch: ["#c4b5fd", "#8b5cf6"],
    dark: { accent: "#c4b5fd", accent2: "#f0abfc", accent3: "#a78bfa", ink: "#1e1033" },
    light: { accent: "#6d28d9", accent2: "#a21caf", accent3: "#7e22ce", ink: "#ffffff" },
  },
  {
    id: "plum", name: "Neon plum", swatch: ["#e9d5ff", "#c084fc"],
    dark: { accent: "#e9d5ff", accent2: "#c084fc", accent3: "#a855f7", ink: "#1f0a2e" },
    light: { accent: "#7e22ce", accent2: "#a21caf", accent3: "#6d28d9", ink: "#ffffff" },
  },
  {
    id: "rose", name: "Cosmic rose", swatch: ["#f0abfc", "#e879f9"],
    dark: { accent: "#f0abfc", accent2: "#e879f9", accent3: "#c084fc", ink: "#2b0b33" },
    light: { accent: "#a21caf", accent2: "#be185d", accent3: "#7e22ce", ink: "#ffffff" },
  },
  {
    id: "crimson", name: "Canyon red", swatch: ["#fca5a5", "#f43f5e"],
    dark: { accent: "#fca5a5", accent2: "#fb7185", accent3: "#f43f5e", ink: "#2b0a10" },
    light: { accent: "#b91c1c", accent2: "#be123c", accent3: "#9f1239", ink: "#ffffff" },
  },
  {
    id: "ember", name: "Ember orange", swatch: ["#fdba74", "#f59e0b"],
    dark: { accent: "#fdba74", accent2: "#fb7185", accent3: "#f59e0b", ink: "#2b1206" },
    light: { accent: "#9a3412", accent2: "#9f1239", accent3: "#92400e", ink: "#ffffff" },
  },
  {
    id: "gold", name: "Harvest gold", swatch: ["#fcd34d", "#f59e0b"],
    dark: { accent: "#fcd34d", accent2: "#fbbf24", accent3: "#f59e0b", ink: "#2a1e05" },
    light: { accent: "#854d0e", accent2: "#92400e", accent3: "#713f12", ink: "#ffffff" },
  },
  {
    id: "forest", name: "Moss green", swatch: ["#a3e635", "#4ade80"],
    dark: { accent: "#a3e635", accent2: "#4ade80", accent3: "#65a30d", ink: "#14230a" },
    light: { accent: "#3f6212", accent2: "#15803d", accent3: "#4d7c0f", ink: "#ffffff" },
  },
  {
    id: "stone", name: "Warm stone", swatch: ["#e7d3b3", "#f0a97a"],
    dark: { accent: "#e7d3b3", accent2: "#f0a97a", accent3: "#cbb38f", ink: "#2a1c10" },
    light: { accent: "#7c5a2a", accent2: "#9a3412", accent3: "#6b5a1e", ink: "#ffffff" },
  },
  {
    id: "silver", name: "Silver glass", swatch: ["#f4f4f5", "#cbd5e1"],
    dark: { accent: "#f4f4f5", accent2: "#cbd5e1", accent3: "#d4d4d8", ink: "#111114" },
    light: { accent: "#3f3f46", accent2: "#52525b", accent3: "#71717a", ink: "#ffffff" },
  },
];

export const ACCENT_MAP = new Map(ACCENTS.map((accent) => [accent.id, accent]));

export function accentFor(id: string | undefined | null, mode: ThemeMode): AccentColors {
  const entry = (id && ACCENT_MAP.get(id as AccentId)) || ACCENT_MAP.get("aurora")!;
  return mode === "light" ? entry.light : entry.dark;
}

/* ---------- token generation ---------- */

const DISPLAY_FONTS: Record<NonNullable<Theme["display"]>, string> = {
  sans: 'var(--font-sans)',
  serif: '"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, "Times New Roman", serif',
};

function hexToDataColor(hex: string): string {
  return `%23${hex.replace("#", "")}`;
}

/** A two-axis gradient so hero copy stays legible over any photograph. */
function heroScrim(theme: Theme): string {
  const shade = theme.mode === "dark" ? theme.colors.bg0 : theme.colors.bg1;
  const [edge, mid, soft, bottom] = theme.mode === "dark" ? [90, 70, 30, 62] : [86, 66, 26, 62];
  return [
    `linear-gradient(90deg, color-mix(in srgb, ${shade} ${edge}%, transparent) 0%, color-mix(in srgb, ${shade} ${mid}%, transparent) 42%, color-mix(in srgb, ${shade} ${soft}%, transparent) 72%, color-mix(in srgb, ${shade} ${bottom}%, transparent) 100%)`,
    `linear-gradient(0deg, color-mix(in srgb, ${shade} ${bottom}%, transparent), transparent 58%)`,
  ].join(", ");
}

/** Every CSS custom property a theme controls. */
export function themeVars(theme: Theme, accentId: string = theme.accent): Record<string, string> {
  const c = theme.colors;
  const accent = accentFor(accentId, theme.mode);
  return {
    "--bg-0": c.bg0,
    "--bg-1": c.bg1,
    "--ink": c.ink,
    "--ink-soft": c.inkSoft,
    "--ink-faint": c.inkFaint,
    "--line": c.line,
    "--line-strong": c.lineStrong,
    "--panel": c.panel,
    "--panel-2": c.panel2,
    "--field": c.field,
    "--hover": c.hover,
    "--glass-highlight": c.highlight,
    "--scrim": c.scrim,
    "--shadow-lg": `0 34px 90px -40px ${c.shadow}`,
    "--shadow-sm": `0 16px 44px -30px ${c.shadow}`,
    "--ok": c.ok,
    "--warn": c.warn,
    "--danger": c.danger,
    "--info": c.info,
    "--accent": accent.accent,
    "--accent-2": accent.accent2,
    "--accent-3": accent.accent3,
    "--accent-ink": accent.ink,
    "--scene-photo": `url("${theme.photo}")`,
    "--scene-thumb": `url("${theme.photo.replace("/wallpapers/", "/wallpapers/thumbs/")}")`,
    "--scene-photo-opacity": String(theme.photoOpacity),
    "--scene-photo-filter": theme.photoFilter,
    "--scene-hero-position": theme.heroPos,
    "--hero-scrim": heroScrim(theme),
    "--hero-ink": c.heroInk ?? (theme.mode === "dark" ? "#f7fdfa" : c.ink),
    "--hero-ink-soft": c.heroInkSoft ?? (theme.mode === "dark" ? "#d6ebe1" : c.inkSoft),
    "--saver-scrim": `radial-gradient(900px 600px at 50% 40%, color-mix(in srgb, ${c.bg1} 55%, transparent), color-mix(in srgb, ${c.bg0} 94%, transparent))`,
    "--select-chevron": `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath d='M1 1.5l5 5 5-5' stroke='${hexToDataColor(c.inkSoft)}' stroke-width='1.6' fill='none' stroke-linecap='round'/%3E%3C/svg%3E")`,
    "--font-display": DISPLAY_FONTS[theme.display ?? "sans"],
    "--theme-shadow-color": c.shadow,
  };
}

/** Apply a theme (plus accent) to a document root. */
export function applyTheme(root: HTMLElement, theme: Theme, accentId: string) {
  const vars = themeVars(theme, accentId);
  for (const [name, value] of Object.entries(vars)) root.style.setProperty(name, value);
  root.style.colorScheme = theme.mode;
  root.dataset.look = theme.id;
  root.dataset.theme = theme.mode;
  root.dataset.accent = accentId;
}
