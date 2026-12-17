import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, ChevronRight } from "lucide-react";
import type { AgentModel } from "../lib/agentModels";

export interface ProviderGroup {
  id: string;
  label: string;
  dotClass: string;
  models: AgentModel[];
}

const PROVIDER_META: Record<string, { label: string; dotClass: string; order: number }> = {
  openai: { label: "OpenAI", dotClass: "is-openai", order: 0 },
  claude: { label: "Claude", dotClass: "is-claude", order: 1 },
  google: { label: "Google", dotClass: "is-google", order: 2 },
  grok: { label: "xAI Grok", dotClass: "is-grok", order: 3 },
  local: { label: "Local AI", dotClass: "is-local", order: 4 },
  other: { label: "Other", dotClass: "is-other", order: 5 },
};

export function providerKeyForModel(entry: AgentModel): string {
  const provider = String(entry.provider || "").toLowerCase();
  const id = String(entry.id || "").toLowerCase();
  if (provider === "chatgpt" || provider === "codex" || provider === "openai" || id.startsWith("gpt-")) {
    return "openai";
  }
  if (provider === "claude" || provider === "anthropic" || id.startsWith("claude")) {
    return "claude";
  }
  if (provider === "gemini" || provider === "antigravity" || provider === "google" || id.startsWith("gemini")) {
    return "google";
  }
  if (provider === "grok" || provider === "xai" || id.startsWith("grok")) {
    return "grok";
  }
  if (provider === "local" || provider === "ollama" || provider === "lmstudio" || id.startsWith("local:")) {
    return "local";
  }
  return "other";
}

export function groupModelsByProvider(models: AgentModel[]): ProviderGroup[] {
  const buckets = new Map<string, AgentModel[]>();
  for (const entry of models) {
    const key = providerKeyForModel(entry);
    const list = buckets.get(key);
    if (list) list.push(entry);
    else buckets.set(key, [entry]);
  }
  return [...buckets.entries()]
    .sort(([a], [b]) => (PROVIDER_META[a]?.order ?? 99) - (PROVIDER_META[b]?.order ?? 99))
    .map(([key, items]) => ({
      id: key,
      label: PROVIDER_META[key]?.label ?? key,
      dotClass: PROVIDER_META[key]?.dotClass ?? "is-other",
      models: items,
    }));
}

function cleanModelLabel(label: string): string {
  return label.trim().replace(/\s*\([^()]+\)\s*$/, "").trim() || label.trim();
}

function menuPosition(rect: DOMRect, placement: "up" | "down"): CSSProperties {
  const edge = 10;
  const gap = 6;
  const menuWidth = Math.min(184 + gap + 264, window.innerWidth - 2 * edge);
  const above = rect.top - gap - edge;
  const below = window.innerHeight - rect.bottom - gap - edge;
  const preferredSpace = placement === "up" ? above : below;
  const openUp = preferredSpace >= 220 ? placement === "up" : above > below;
  const flipLeft = rect.left + menuWidth + edge > window.innerWidth && rect.right >= menuWidth + edge;

  // The menu lives in a body portal, outside the trigger's placement classes.
  // Pin both axes once, so a larger submenu grows away from the provider rows.
  return {
    position: "fixed",
    ...(openUp ? { bottom: window.innerHeight - rect.top + gap } : { top: rect.bottom + gap }),
    alignItems: openUp ? "flex-end" : "flex-start",
    ...(flipLeft
      ? { right: Math.max(edge, window.innerWidth - rect.right) }
      : { left: Math.max(edge, Math.min(rect.left, window.innerWidth - menuWidth - edge)) }),
    flexDirection: flipLeft ? "row-reverse" : "row",
    maxWidth: menuWidth,
    maxHeight: Math.max(0, openUp ? above : below),
  };
}

export interface ModelPickerProps {
  ariaLabel: string;
  models: AgentModel[];
  value: string;
  disabled?: boolean;
  placement?: "up" | "down";
  className?: string;
  onChange: (modelId: string) => void;
  onOpen?: () => void;
}

export function ModelPicker({
  ariaLabel,
  models,
  value,
  disabled = false,
  placement = "up",
  className = "",
  onChange,
  onOpen,
}: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [activeProvider, setActiveProvider] = useState<string | null>(null);
  const [popoverStyle, setPopoverStyle] = useState<CSSProperties>();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const groups = useMemo(() => groupModelsByProvider(models), [models]);
  const selectedModel = useMemo(
    () => models.find((entry) => entry.id === value) ?? { id: value, label: value },
    [models, value],
  );
  const selectedProviderId = useMemo(() => providerKeyForModel(selectedModel), [selectedModel]);
  const activeGroup = useMemo(
    () => groups.find((group) => group.id === activeProvider) ?? null,
    [activeProvider, groups],
  );

  useEffect(() => {
    if (disabled && open) {
      setOpen(false);
      setActiveProvider(null);
    }
  }, [disabled, open]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (rootRef.current?.contains(target) || popoverRef.current?.contains(target)) return;
      setOpen(false);
      setActiveProvider(null);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        // Dismiss this menu before the editor's Escape shortcut closes its chat.
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        setActiveProvider(null);
        triggerRef.current?.focus({ preventScroll: true });
      }
    };
    const handleResize = () => {
      setOpen(false);
      setActiveProvider(null);
    };
    const handleScroll = (event: Event) => {
      const target = event.target;
      if (popoverRef.current && target instanceof Node && popoverRef.current.contains(target)) return;
      const affectsAnchor = target === document
        || target === window
        || (target instanceof Node && Boolean(rootRef.current && target.contains(rootRef.current)));
      if (!affectsAnchor) return;
      setOpen(false);
      setActiveProvider(null);
    };
    window.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown, true);
    window.addEventListener("resize", handleResize);
    window.addEventListener("scroll", handleScroll, true);
    return () => {
      window.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown, true);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("scroll", handleScroll, true);
    };
  }, [open]);

  const toggleOpen = () => {
    if (disabled) return;
    const next = !open;
    if (next) {
      onOpen?.();
      const rect = triggerRef.current?.getBoundingClientRect();
      setPopoverStyle(rect && (rect.width || rect.height) ? menuPosition(rect, placement) : undefined);
    }
    setActiveProvider(null);
    setOpen(next);
  };

  const openProvider = (providerId: string) => {
    setActiveProvider(providerId);
  };

  const selectModel = (modelId: string) => {
    onChange(modelId);
    setOpen(false);
    setActiveProvider(null);
    triggerRef.current?.focus({ preventScroll: true });
  };

  const selectedProviderMeta = PROVIDER_META[selectedProviderId] ?? PROVIDER_META.other;

  return (
    <div
      className={`model-picker${open ? " is-open" : ""}${placement === "down" ? " is-down" : " is-up"}${className ? ` ${className}` : ""}`}
      ref={rootRef}
    >
      <button
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={ariaLabel}
        className="model-picker-trigger"
        data-value={value}
        disabled={disabled}
        onClick={toggleOpen}
        ref={triggerRef}
        title={selectedModel.label}
        type="button"
      >
        <span aria-hidden="true" className={`model-picker-dot ${selectedProviderMeta.dotClass}`} />
        <span className="model-picker-trigger-label">{cleanModelLabel(selectedModel.label)}</span>
        <ChevronDown aria-hidden="true" className="model-picker-caret" size={13} />
      </button>

      {open && (() => {
        const popover = (
          <div
            aria-label={`${ariaLabel} providers`}
            className="model-picker-popover"
            ref={popoverRef}
            role="menu"
            style={popoverStyle}
          >
            <div className="model-picker-providers">
              {groups.map((group) => {
                const isSelectedProvider = group.id === selectedProviderId;
                const isExpanded = activeProvider === group.id;
                return (
                  <button
                    aria-expanded={isExpanded}
                    aria-haspopup="menu"
                    className={`model-picker-provider-row${isExpanded ? " is-hovered" : ""}${isSelectedProvider ? " is-current" : ""}`}
                    key={group.id}
                    onClick={() => openProvider(group.id)}
                    onFocus={() => openProvider(group.id)}
                    onMouseEnter={() => openProvider(group.id)}
                    role="menuitem"
                    type="button"
                  >
                    <span className="model-picker-provider-left">
                      <span aria-hidden="true" className={`model-picker-dot ${group.dotClass}`} />
                      <span className="model-picker-provider-name">{group.label}</span>
                    </span>
                    <span className="model-picker-provider-right">
                      <span className="model-picker-count">{group.models.length}</span>
                      <ChevronRight aria-hidden="true" size={13} style={popoverStyle?.right !== undefined ? { transform: "rotate(180deg)" } : undefined} />
                    </span>
                  </button>
                );
              })}
            </div>

            {activeGroup && (
              <div
                aria-label={`${activeGroup.label} models`}
                className="model-picker-submenu"
                role="menu"
              >
                <div className="model-picker-submenu-head">
                  <span aria-hidden="true" className={`model-picker-dot ${activeGroup.dotClass}`} />
                  <strong>{activeGroup.label}</strong>
                  <small>{activeGroup.models.length} option{activeGroup.models.length === 1 ? "" : "s"}</small>
                </div>
                <div className="model-picker-options">
                  {activeGroup.models.map((entry) => {
                    const active = entry.id === value;
                    const displayName = cleanModelLabel(entry.label);
                    return (
                      <button
                        aria-checked={active}
                        className={`model-picker-option${active ? " is-selected" : ""}`}
                        key={entry.id}
                        onClick={() => selectModel(entry.id)}
                        role="menuitemradio"
                        title={entry.label}
                        type="button"
                      >
                        <span className="model-picker-option-main">{displayName}</span>
                        {active && <Check aria-hidden="true" className="model-picker-check" size={13} />}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        );
        return popoverStyle && typeof document !== "undefined" ? createPortal(popover, document.body) : popover;
      })()}
    </div>
  );
}
