export function audioAssetUrl(asset: string, catalogueMusic = false): string {
  const filename = asset.split(/[\\/]/).pop() ?? "";
  const normalized = asset.replace(/\\/g, "/");
  const isCatalogueTrack = catalogueMusic && /(?:^|\/)music\/music-[^/]+\.wav$/i.test(normalized);
  return `${isCatalogueTrack ? "/api/music/" : "/api/broll/"}${encodeURIComponent(filename)}`;
}
