import { useState, useSyncExternalStore, type CSSProperties } from "react";
import { Bold, Check, EyeOff, Footprints, Moon, Pipette, Sparkles, Sun, SunMoon } from "lucide-react";
import {
  ACCENTS, AGENT_TEXT_COLORS, BACKGROUND_COLORS, CHAT_TEXT_SIZES, USER_TEXT_COLORS,
  currentAppearance, resolveAccentColor, resolveBackgroundColor, resolveChatTextColor,
  subscribeAppearance, updateAppearance, type Appearance,
} from "../lib/appearance";
import { selectTheme } from "../lib/themes";
import "./AppearanceSettings.css";

export function AppearanceSettings() {
  const prefs = useSyncExternalStore(subscribeAppearance, currentAppearance);
  const [saveFailed, setSaveFailed] = useState(false);
  const set = (change: Partial<Appearance>) => setSaveFailed(!updateAppearance(change));
  const activeAccentHex = resolveAccentColor(prefs.accent);
  const isCustomAccent = prefs.accent.startsWith("#");
  const activeAgentTextHex = resolveChatTextColor(prefs.agentTextColor, prefs.mode, prefs.mode === "light" ? "#1e293b" : "#e2e8f0");
  const isCustomAgentText = prefs.agentTextColor.startsWith("#");
  const activeUserTextHex = resolveChatTextColor(prefs.userTextColor, prefs.mode, prefs.mode === "light" ? "#0f172a" : "#ffffff");
  const isCustomUserText = prefs.userTextColor.startsWith("#");
  const activeBgHex = resolveBackgroundColor(prefs.backgroundColor, prefs.mode);
  const isCustomBg = prefs.backgroundColor.startsWith("#");
  const pickBackground = (backgroundColor: string) => {
    const savedAppearance = updateAppearance({ backgroundColor });
    const savedTheme = selectTheme("none");
    setSaveFailed(!savedAppearance || !savedTheme);
  };

  return <section aria-labelledby="appearance-heading" className="settings-card settings-appearance-card">
    <header><span><SunMoon size={18} /></span><div><h2 id="appearance-heading">Appearance</h2><p>Light or dark, your highlight colour, and how the AI editor's chat reads. Pictures, video and your clips never change.</p></div></header>

    <div className="appearance-grid">
      <div className="appearance-field">
        <span id="appearance-mode-label">Mode</span>
        <div aria-labelledby="appearance-mode-label" className="appearance-segmented" role="radiogroup">
          <button aria-checked={prefs.mode === "dark"} onClick={() => set({ mode: "dark" })} role="radio" type="button"><Moon size={14} /> Dark</button>
          <button aria-checked={prefs.mode === "light"} onClick={() => set({ mode: "light" })} role="radio" type="button"><Sun size={14} /> Light</button>
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-accent-label">Highlight colour</span>
        <div aria-labelledby="appearance-accent-label" className="appearance-swatches" role="radiogroup">
          {ACCENTS.map((accent) => <button aria-checked={prefs.accent === accent.id} aria-label={accent.name} className="appearance-swatch" key={accent.id}
            onClick={() => set({ accent: accent.id })} role="radio" style={{ "--swatch": accent.hex } as CSSProperties} title={accent.name} type="button">
            {prefs.accent === accent.id && <Check size={14} />}
          </button>)}
          <label className={`appearance-swatch appearance-color-picker${isCustomAccent ? " is-active" : ""}`} style={{ "--swatch": activeAccentHex } as CSSProperties} title="Pick any custom highlight colour">
            <Pipette size={13} />
            <input aria-label="Custom highlight colour" onChange={(event) => set({ accent: event.target.value })} type="color" value={activeAccentHex} />
          </label>
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-size-label">Chat text size</span>
        <div aria-labelledby="appearance-size-label" className="appearance-segmented" role="radiogroup">
          {CHAT_TEXT_SIZES.map((size) => <button aria-checked={prefs.chatTextSize === size.id} key={size.id} onClick={() => set({ chatTextSize: size.id })} role="radio" type="button">
            <span style={{ fontSize: `${Math.round(size.px * 0.9)}px` }}>Aa</span> {size.name}
          </button>)}
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-weight-label">Chat text weight</span>
        <div aria-labelledby="appearance-weight-label" className="appearance-segmented" role="radiogroup">
          <button aria-checked={!prefs.chatTextBold} onClick={() => set({ chatTextBold: false })} role="radio" type="button">Regular</button>
          <button aria-checked={prefs.chatTextBold} onClick={() => set({ chatTextBold: true })} role="radio" type="button"><Bold size={14} /> Bold</button>
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-text-label">AI text colour</span>
        <div aria-labelledby="appearance-text-label" className="appearance-chips" role="radiogroup">
          {AGENT_TEXT_COLORS.map((color) => <button aria-checked={prefs.agentTextColor === color.id} key={color.id} onClick={() => set({ agentTextColor: color.id })} role="radio" type="button">
            <i style={{ background: (prefs.mode === "light" ? color.light : color.dark) ?? "var(--text-2)" }} /> {color.name}
          </button>)}
          <label className={`appearance-chip-picker${isCustomAgentText ? " is-active" : ""}`} title="Pick any custom AI text colour">
            <i className={isCustomAgentText ? "" : "is-spectrum"} style={isCustomAgentText ? { background: activeAgentTextHex } : undefined} />
            <span>Custom</span>
            <Pipette size={11} />
            <input aria-label="Custom AI text colour" onChange={(event) => set({ agentTextColor: event.target.value })} type="color" value={activeAgentTextHex} />
          </label>
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-user-text-label">Your text colour</span>
        <div aria-labelledby="appearance-user-text-label" className="appearance-chips" role="radiogroup">
          {USER_TEXT_COLORS.map((color) => <button aria-checked={prefs.userTextColor === color.id} key={color.id} onClick={() => set({ userTextColor: color.id })} role="radio" type="button">
            <i style={{ background: (prefs.mode === "light" ? color.light : color.dark) ?? "var(--text)" }} /> {color.name}
          </button>)}
          <label className={`appearance-chip-picker${isCustomUserText ? " is-active" : ""}`} title="Pick any custom text colour">
            <i className={isCustomUserText ? "" : "is-spectrum"} style={isCustomUserText ? { background: activeUserTextHex } : undefined} />
            <span>Custom</span>
            <Pipette size={11} />
            <input aria-label="Custom your text colour" onChange={(event) => set({ userTextColor: event.target.value })} type="color" value={activeUserTextHex} />
          </label>
        </div>
      </div>

      <div className="appearance-field">
        <span id="appearance-bg-label">Background colour</span>
        <div aria-labelledby="appearance-bg-label" className="appearance-swatches" role="radiogroup">
          {BACKGROUND_COLORS.map((bg) => {
            const hex = prefs.mode === "light" ? bg.light : bg.dark;
            const checked = prefs.backgroundColor === bg.id;
            return <button aria-checked={checked} aria-label={bg.name} className="appearance-swatch appearance-bg-swatch" key={bg.id}
              onClick={() => pickBackground(bg.id)} role="radio" style={{ "--swatch": hex } as CSSProperties} title={bg.name} type="button">
              {checked && <Check size={14} />}
            </button>;
          })}
          <label className={`appearance-swatch appearance-color-picker${isCustomBg ? " is-active" : ""}`} style={{ "--swatch": activeBgHex } as CSSProperties} title="Pick any custom background colour">
            <Pipette size={13} />
            <input aria-label="Custom background colour" onChange={(event) => pickBackground(event.target.value)} type="color" value={activeBgHex} />
          </label>
        </div>
        <small className="appearance-hint">Picking a solid colour switches off theme artwork — pick any wallpaper in Themes to bring it back.</small>
      </div>

      <div className="appearance-field">
        <span id="appearance-crab-label">Crab in the top bar</span>
        <div aria-labelledby="appearance-crab-label" className="appearance-segmented" role="radiogroup">
          <button aria-checked={prefs.topBarCrab} onClick={() => set({ topBarCrab: true })} role="radio" type="button"><Footprints size={14} /> Walking</button>
          <button aria-checked={!prefs.topBarCrab} onClick={() => set({ topBarCrab: false })} role="radio" type="button"><EyeOff size={14} /> Hidden</button>
        </div>
      </div>
    </div>

    <div aria-label="Chat preview" className="appearance-preview">
      <div className="agent-message codex-assistant"><span><Sparkles size={11} /> AI editor</span><p>I found 6 strong moments in this episode. The best one starts at 12:40, where the story finally pays off.</p></div>
      <div className="agent-message codex-user"><span>You</span><p>Make the first one a bit shorter.</p></div>
    </div>

    <p className="theme-save-note" role="status">{saveFailed ? "Applied for now. This window could not save your choice for next time." : "Applied instantly and saved on this device."}</p>
  </section>;
}
