import type { NaturePreferences } from "./types";
import { ACCENTS, THEMES, THEME_MAP, themeFor, type AccentId, type Theme } from "./themes";

export { ACCENTS, THEMES, themeFor };
export type { Theme };

/** A theme plus the preference patch that applies it. */
export type Look = {
  id: string;
  name: string;
  note: string;
  mode: Theme["mode"];
  accent: AccentId;
  theme: Theme;
  values: Partial<NaturePreferences>;
};

/**
 * Every bundled theme. Applying one sets its photograph, its palette, its
 * accent and its glass/radius defaults in a single preference write.
 */
export const LOOKS: Look[] = THEMES.map((theme) => ({
  id: theme.id,
  name: theme.name,
  note: theme.note,
  mode: theme.mode,
  accent: theme.accent,
  theme,
  values: {
    look: theme.id,
    theme: theme.mode,
    accent: theme.accent,
    wallpaper: theme.id,
    wallpaper_custom: "",
    glass: theme.glass,
    blur: theme.blur,
    radius: theme.radius,
  },
}));

export const LOOK_MAP = new Map(LOOKS.map((look) => [look.id, look]));

/** Wallpapers from earlier builds map onto the theme that replaced them. */
const LEGACY_WALLPAPERS: Record<string, string> = {
  forest: "moss",
  coast: "mist",
  ember_old: "ember",
  cosmos: "midnight",
};

/**
 * Keep stored preferences pointing at themes that still exist. Older rows
 * have no `look`, so the theme is derived from the wallpaper they saved.
 */
export function normaliseLook(prefs: NaturePreferences): NaturePreferences {
  const wallpaper = LEGACY_WALLPAPERS[prefs.wallpaper] ?? prefs.wallpaper;
  const stored = prefs.look && THEME_MAP.has(prefs.look) ? prefs.look : "";
  const look = stored || (THEME_MAP.has(wallpaper) ? wallpaper : "odyssey");
  const mode = themeFor(look)?.mode ?? "dark";
  return {
    ...prefs,
    look,
    wallpaper,
    // A theme owns its light/dark mode; "adaptive" only survives on a
    // custom photograph, where the stored mode still makes sense.
    theme: themeFor(look) ? mode : prefs.theme,
  };
}

/** The theme behind the current preferences, if one is selected. */
export function currentLook(prefs: NaturePreferences): Look | undefined {
  return LOOK_MAP.get(prefs.look) ?? LOOK_MAP.get(prefs.wallpaper);
}

export function currentTheme(prefs: NaturePreferences): Theme | undefined {
  return currentLook(prefs)?.theme;
}
