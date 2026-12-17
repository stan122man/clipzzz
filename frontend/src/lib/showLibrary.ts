import type { Profile } from "../types";

export type ClipCategoryKey = "all" | `profile:${string}`;

export function libraryCategories(profiles: Profile[]) {
  const categories: Array<{ key: ClipCategoryKey; label: string; profile?: Profile }> = [
    { key: "all", label: "All clips" },
  ];
  for (const profile of profiles) {
    // An ID is stable through a rename. Similar show names must never merge tabs.
    categories.push({ key: `profile:${profile.id}`, label: profile.name.replace(/\s+clips$/i, ""), profile });
  }
  return categories;
}

export function categoryForProfile(profiles: Profile[], profileId?: string): ClipCategoryKey {
  return libraryCategories(profiles).find(({ profile }) => profile?.id === profileId)?.key ?? "all";
}

const lettersOnly = (value: string) => value.toLocaleLowerCase().replace(/[^a-z0-9]/g, "");

/** A readable name for a full-show card: "Field.Notes.S05E08.1080p.WEB.mkv" becomes "Field Notes — Season 5, Episode 8". */
export function fullShowTitle(sourceName?: string, showName?: string): string {
  const base = (sourceName ?? "").replace(/\.[a-z0-9]{2,4}$/i, "").replace(/\s*\[[\w-]{11}\]\s*$/, "").trim();
  // Only dotted/underscored file names are rewritten; a title someone typed is kept as written.
  if (/\s/.test(base)) return base.replace(/\s{2,}/g, " ") || "Full show";
  const episode = base.match(/(?:^|[._-])S(\d{1,2})[._-]?E(\d{1,3})(?=$|[._-])/i);
  if (episode) {
    const fromFile = base.slice(0, episode.index).replace(/[._]+/g, " ").trim();
    const show = showName?.replace(/\s+clips$/i, "").trim();
    const sameShow = show && fromFile && (lettersOnly(show).includes(lettersOnly(fromFile)) || lettersOnly(fromFile).includes(lettersOnly(show)));
    return `${(sameShow ? show : fromFile || show) || "Episode"} — Season ${Number(episode[1])}, Episode ${Number(episode[2])}`;
  }
  return base.replace(/[._]+/g, " ").replace(/\s{2,}/g, " ").trim() || "Full show";
}
