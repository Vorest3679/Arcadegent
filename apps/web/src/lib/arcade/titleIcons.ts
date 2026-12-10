// Resolves arcade title names (including CN/JP/EN Nearcade variants) to uniform
// 96x96 WebP icon assets under `public/icons/titles/`. Images are lazy-loaded by <img>.

const NORMALIZE_RE = /[\s_\-./()（）·'"`~!@#$%^&*+=,:;?!]+/g;

const TITLE_ICON_SLUG_BY_KEY: Record<string, string> = {
  // Canonical BEMANICN titles
  chunithm: "chunithm",
  dancerush: "dancerush",
  danzbase: "danzbase",
  djmaxtechnika: "djmax-technika",
  danceevolution: "dance-evolution",
  gddrummania: "gitadora",
  gdguitarfreaks: "gitadora",
  groovecoaster: "groove-coaster",
  pumpitup: "pump-it-up",
  popnmusic: "popn-music",
  projectdivaarcade: "project-diva-arcade",
  reflecbeat: "reflec-beat",
  soundvoltex: "sound-voltex",
  wacca: "wacca",
  beatmaniaiidx: "beatmania-iidx",
  jubeat: "jubeat",
  jubeat音乐魔方: "jubeat-cn",
  maimaidx: "maimai-dx",
  maimai: "maimai",
  太鼓之达人: "taiko",
  太鼓达人旧代: "taiko",
  头文字d: "initial-d",
  宝可梦加傲乐: "pokemon-gaole",
  宝可梦明耀之星: "pokemon-mezastar",
  星光: "topstar",
  湾岸midnight: "wangan-midnight",
  舞立方evo: "dance3-evo",
  音击: "ongeki",
  鼓王: "igs-drum",

  // Common CN / JP / international aliases from Nearcade & user data
  maimaidxinternational: "maimai-dx",
  maimaiでらっくす: "maimai-dx",
  舞萌dx: "maimai-dx",
  舞萌: "maimai",
  中二节奏: "chunithm",
  中二节奏手台: "chunithm",
  ongeki: "ongeki",
  オンゲキ: "ongeki",
  音击手台: "ongeki",
  sdvx: "sound-voltex",
  音律炫动: "sound-voltex",
  iidx: "beatmania-iidx",
  ubeat: "jubeat",
  乐动魔方: "jubeat",
  drummania: "gitadora",
  guitarfreaks: "gitadora",
  gitadora: "gitadora",
  音炫轨道: "groove-coaster",
  舞战纪: "danzbase",
  djmax: "djmax-technika",
  初音ミクprojectdivaarcade: "project-diva-arcade",
  华卡音舞: "wacca",
  泵动巅峰: "pump-it-up",
  太鼓の達人: "taiko",
  taikonotatsujin: "taiko",
  wadaikomaster: "taiko",
  "dance³evo": "dance3-evo",
  dance3evo: "dance3-evo",
  舞立方: "dance3-evo",
  舞立方一代: "dance3-evo",
  舞立方秀: "dance3-evo",
  percussionmaster: "igs-drum",
  狂熱鼓手v7: "igs-drum"
};

function normalizeTitleKey(value?: string | null): string {
  if (!value) {
    return "";
  }
  return value.trim().toLowerCase().replace(NORMALIZE_RE, "");
}

function slugToUrl(slug: string): string {
  return `/icons/titles/${slug}.webp`;
}

export function resolveTitleIconUrl(titleName?: string | null): string | null {
  const key = normalizeTitleKey(titleName);
  if (!key) {
    return null;
  }
  const direct = TITLE_ICON_SLUG_BY_KEY[key];
  if (direct) {
    return slugToUrl(direct);
  }
  if (key.startsWith("maimaidx") || key.startsWith("舞萌dx")) {
    return slugToUrl("maimai-dx");
  }
  if (key.startsWith("maimai") || key.startsWith("舞萌")) {
    return slugToUrl("maimai");
  }
  if (key.startsWith("chunithm") || key.startsWith("中二节奏")) {
    return slugToUrl("chunithm");
  }
  if (key.startsWith("soundvoltex")) {
    return slugToUrl("sound-voltex");
  }
  if (key.startsWith("太鼓")) {
    return slugToUrl("taiko");
  }
  return null;
}
