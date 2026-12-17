import { useEffect } from "react";
import { api } from "../api";

export function CustomFontFaces() {
  useEffect(() => {
    let active = true;
    void api.fonts().then((catalogue) => {
      if (!active) return;
      const old = document.head.querySelector("style[data-stanley-custom-fonts]");
      old?.remove();
      if (!catalogue.customFonts?.length) return;
      const style = document.createElement("style");
      style.dataset.stanleyCustomFonts = "true";
      style.textContent = catalogue.customFonts.map((font) => {
        const family = font.family.replace(/[\\']/g, "\\$&");
        const source = font.url.replace(/[\\']/g, "\\$&");
        return `@font-face{font-family:'${family}';src:url('${source}');font-display:swap;}`;
      }).join("\n");
      document.head.append(style);
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);
  return null;
}
