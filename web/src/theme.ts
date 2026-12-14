/** Colour themes. Each one swaps the palette's CSS variables (see index.css); nothing else changes. */
export type ThemeId = "sage" | "lavender" | "ocean" | "dark" | "midnight";

export const THEMES: { id: ThemeId; label: string; dark: boolean; swatch: [string, string] }[] = [
  { id: "sage", label: "Sage", dark: false, swatch: ["#f6f4ee", "#4f6f52"] },
  { id: "lavender", label: "Lavender", dark: false, swatch: ["#f5f3f8", "#6f52a8"] },
  { id: "ocean", label: "Ocean", dark: false, swatch: ["#f2f6f8", "#2b6f9b"] },
  { id: "dark", label: "Dark", dark: true, swatch: ["#15171a", "#8fb893"] },
  { id: "midnight", label: "Midnight", dark: true, swatch: ["#141219", "#b49ce3"] },
];

const KEY = "analyst:theme";

export function savedTheme(): ThemeId {
  const v = localStorage.getItem(KEY);
  if (THEMES.some((t) => t.id === v)) return v as ThemeId;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "sage";
}

export function applyTheme(id: ThemeId) {
  const theme = THEMES.find((t) => t.id === id) ?? THEMES[0];
  const root = document.documentElement;
  root.dataset.theme = theme.id;
  root.style.colorScheme = theme.dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme.swatch[0]);
  localStorage.setItem(KEY, theme.id);
}
