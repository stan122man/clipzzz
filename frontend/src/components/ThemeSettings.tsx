import { useMemo, useState, useSyncExternalStore } from "react";
import { Ban, CheckCircle2, Palette, Search } from "lucide-react";
import { currentTheme, NO_THEME, selectTheme, subscribeTheme, THEMES } from "../lib/themes";
import "./ThemeSettings.css";

const ALL_THEME_OPTIONS = [NO_THEME, ...THEMES] as const;

export function ThemeSettings() {
  const selected = useSyncExternalStore(subscribeTheme, currentTheme);
  const [saveFailed, setSaveFailed] = useState(false);
  const [query, setQuery] = useState("");
  const current = ALL_THEME_OPTIONS.find((theme) => theme.id === selected) ?? THEMES[0];
  const filtered = useMemo(() => {
    const q = query.trim().toLocaleLowerCase();
    if (!q) return ALL_THEME_OPTIONS;
    return ALL_THEME_OPTIONS.filter((theme) => `${theme.name} ${theme.description} ${theme.id === "none" ? "plain solid color colour blank" : ""}`.toLocaleLowerCase().includes(q));
  }, [query]);

  return (
    <section aria-labelledby="themes-heading" className="settings-card settings-themes-card">
      <header className="theme-settings-header">
        <div className="theme-settings-title">
          <span><Palette size={18} /></span>
          <div>
            <h2 id="themes-heading">Themes</h2>
            <p>Static artwork backgrounds or a plain solid colour — your clips and exports stay unchanged.</p>
            <p className="theme-ai-hint">Don’t like any of the themes? Ask your AI to make you more.</p>
          </div>
        </div>
        <strong className="theme-current-pill">Current: {current.name}</strong>
      </header>

      <label className="theme-search-box">
        <Search size={14} />
        <input
          aria-label="Search themes"
          onChange={(event) => setQuery(event.target.value)}
          placeholder={`Search ${THEMES.length} themes or No theme…`}
          type="search"
          value={query}
        />
      </label>

      {filtered.length ? (
        <div aria-label="Background themes" className="theme-grid">
          {filtered.map((theme) => (
            <button
              aria-pressed={selected === theme.id}
              className="theme-option"
              key={theme.id}
              onClick={() => setSaveFailed(!selectTheme(theme.id))}
              type="button"
            >
              <div className={`theme-artwork${theme.id === "none" ? " is-solid" : ""}`}>
                {theme.image ? (
                  <img alt="" decoding="async" height="941" loading="lazy" src={theme.image} width="1672" />
                ) : (
                  <span className="theme-solid-preview"><Ban size={22} /><span>Solid colour</span></span>
                )}
                {selected === theme.id && <span className="theme-selected"><CheckCircle2 size={13} /> Selected</span>}
              </div>
              <span className="theme-name">{theme.name}</span>
              <span className="theme-description">{theme.description}</span>
            </button>
          ))}
        </div>
      ) : (
        <p className="theme-empty">No themes match “{query.trim()}”.</p>
      )}

      <p className="theme-save-note" role="status">
        {saveFailed
          ? "Theme applied for now. This window could not save your choice for next time."
          : selected === "none"
            ? "No theme active. Pick any solid background colour in Appearance."
            : "Applied instantly and saved on this device."}
      </p>
    </section>
  );
}
