const UNIT_TRANSLATION: Record<string, string> = {
  个: "pc",
  只: "pc",
  件: "pc",
  支: "pc",
  条: "pc",
  片: "pc",
  pc: "pc",
  pcs: "pc",
  piece: "pc",
  pieces: "pc",
  包: "bag",
  袋: "bag",
  bag: "bag",
  bags: "bag",
  箱: "ctn",
  ctn: "ctn",
  ctns: "ctn",
  carton: "ctn",
  cartons: "ctn",
  盒: "box",
  box: "box",
  boxes: "box",
  卷: "roll",
  roll: "roll",
  rolls: "roll",
  套: "set",
  set: "set",
  sets: "set",
  米: "m",
  m: "m",
  meter: "m",
  meters: "m",
  码: "yd",
  yd: "yd",
  yds: "yd",
  yard: "yd",
  yards: "yd",
  打: "doz",
  dozen: "doz",
  doz: "doz",
  对: "pair",
  双: "pair",
  pair: "pair",
  pairs: "pair",
  公斤: "kg",
  千克: "kg",
  kg: "kg",
  kgs: "kg",
  克: "g",
  g: "g",
  吨: "ton",
  ton: "ton",
  tons: "ton",
};

export function translateUnitToEnglishSeed(value?: string | null): string {
  const cleaned = String(value ?? "").trim();
  if (!cleaned) {
    return "";
  }
  const normalized = cleaned
    .toLowerCase()
    .replaceAll("（", "(")
    .replaceAll("）", ")")
    .replace(/\s+/g, "")
    .replace(/^[().,，。/\\]+|[().,，。/\\]+$/g, "");
  const translated = UNIT_TRANSLATION[normalized];
  if (translated) {
    return translated;
  }
  return /^[\x00-\x7F]+$/.test(cleaned) ? normalized : cleaned;
}
