import { Layers3, LoaderCircle, Plus, X } from "lucide-react";
import { useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import type { ClipTemplate, Profile } from "../types";

export function contentTypeBrandName(name: string): string {
  return name.replace(/\s+clips$/i, "").trim();
}

export function orderedBrandProfiles(profiles: Profile[]): Profile[] {
  return [...profiles].sort((left, right) =>
    contentTypeBrandName(left.name).localeCompare(contentTypeBrandName(right.name), undefined, { sensitivity: "base" }),
  );
}

interface CreateBrandTemplateDialogProps {
  config: Record<string, unknown>;
  initialProfileId: string;
  onClose: () => void;
  onCreated: (template: ClipTemplate, profile: Profile) => void;
  profiles: Profile[];
  sourceLabel: string;
}

const NEW_CONTENT_TYPE = "__new_content_type__";

export function CreateBrandTemplateDialog({ config, initialProfileId, onClose, onCreated, profiles, sourceLabel }: CreateBrandTemplateDialogProps) {
  const [profileId, setProfileId] = useState(initialProfileId || profiles[0]?.id || "");
  const [contentTypeName, setContentTypeName] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const profile = profiles.find((item) => item.id === profileId);
  const creatingContentType = profileId === NEW_CONTENT_TYPE;
  const create = async () => {
    const cleanName = name.trim();
    const cleanContentType = contentTypeName.trim().replace(/\s+clips$/i, "").trim();
    if (!profileId || !cleanName || busy || (creatingContentType && !cleanContentType)) return;
    setBusy(true); setError("");
    try {
      if (creatingContentType) {
        const baseProfileId = initialProfileId || profiles[0]?.id;
        if (!baseProfileId) throw new Error("Create a first content type before saving this design.");
        const createdProfile = await api.createProfile(`${cleanContentType} Clips`, baseProfileId);
        const inheritedTemplates = await api.templates(createdProfile.id);
        const inherited = inheritedTemplates.find((item) => item.id === createdProfile.defaultTemplateId) ?? inheritedTemplates[0];
        if (!inherited) throw new Error("The new content type was created, but its template could not be opened.");
        const created = await api.updateTemplate({ ...inherited, name: cleanName, config: structuredClone(config) });
        onCreated(created, { ...createdProfile, defaultTemplateId: created.id });
      } else {
        if (!profile) throw new Error("Choose a content type.");
        const created = await api.createTemplate(profile.id, cleanName, structuredClone(config), true);
        onCreated(created, { ...profile, defaultTemplateId: created.id });
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The brand template could not be created.");
    } finally {
      setBusy(false);
    }
  };
  return createPortal(<div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <div aria-labelledby="create-brand-template-title" aria-modal="true" className="create-brand-template-dialog" role="dialog">
      <header><span><Layers3 size={18} /></span><div><small>New brand template</small><h2 id="create-brand-template-title">Save this reel design</h2><p>Start from {sourceLabel}. This becomes the single brand shown for the chosen content type.</p></div><button aria-label="Close create brand template" disabled={busy} onClick={onClose} type="button"><X size={16} /></button></header>
      <label><span>Content type</span><select aria-label="New template content type" disabled={busy} onChange={(event) => { setProfileId(event.target.value); setError(""); }} value={profileId}>{orderedBrandProfiles(profiles).map((item) => <option key={item.id} value={item.id}>{contentTypeBrandName(item.name)}</option>)}<option value={NEW_CONTENT_TYPE}>＋ Create new content type</option></select></label>
      {creatingContentType && <label><span>New content type name</span><input aria-label="New content type name" autoFocus disabled={busy} maxLength={90} onChange={(event) => setContentTypeName(event.target.value)} placeholder="e.g. Weekend interviews" value={contentTypeName} /></label>}
      <label><span>Template name</span><input aria-label="New brand template name" autoFocus={!creatingContentType} disabled={busy} maxLength={100} onChange={(event) => setName(event.target.value)} placeholder={`${creatingContentType ? contentTypeName.trim() || "New" : contentTypeBrandName(profile?.name ?? "New")} brand`} value={name} /></label>
      <p className="create-brand-template-note">{creatingContentType ? "This creates a separate content type and saves this design as its first brand template." : "The previous design remains safely in its history, but only the new default appears in the main Brand templates list."}</p>
      {error && <p className="tool-error" role="alert">{error}</p>}
      <div className="dialog-actions"><button className="secondary-button" disabled={busy} onClick={onClose} type="button">Cancel</button><button className="primary-button" disabled={busy || !profileId || !name.trim() || (creatingContentType && !contentTypeName.trim())} onClick={() => void create()} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} {creatingContentType ? "Create content type & template" : "Create template"}</button></div>
    </div>
  </div>, document.body);
}
