// 翻訳と読み上げの言語。日本語＋20言語。
// - 翻訳：利用者が言語を選んだときだけ、その言語を1回だけ AI で訳して保存する（自動で全言語は作らない）。
// - 読み上げ：端末（ブラウザ）の標準の読み上げ（Web Speech API）を使う。費用は0円。
//   端末にその言語の声が無いときは、ボタンを出さずに分かる言葉で伝える。
// import は型だけ（node --test で直接読む）。api/app/languages.py と同じ並び・同じ code にする。
import type { TranslationLang } from "./types";

export interface LangInfo {
  code: TranslationLang;
  /** その言語での名前（選ぶ欄に出す） */
  label: string;
  /** 日本語での名前（案内の文に使う） */
  ja: string;
  /** 読み上げの声を探す言語タグ（前から順に。前方一致） */
  speech: string[];
}

export const LANGS: LangInfo[] = [
  { code: "ja", label: "日本語", ja: "日本語", speech: ["ja-JP", "ja"] },
  { code: "en", label: "English", ja: "英語", speech: ["en-US", "en-GB", "en"] },
  { code: "zh", label: "简体中文", ja: "中国語（簡体字）", speech: ["zh-CN", "cmn-CN", "zh-Hans", "zh"] },
  { code: "zh-tw", label: "繁體中文", ja: "中国語（繁体字）", speech: ["zh-TW", "cmn-TW", "zh-HK", "zh-Hant"] },
  { code: "ko", label: "한국어", ja: "韓国語", speech: ["ko-KR", "ko"] },
  { code: "vi", label: "Tiếng Việt", ja: "ベトナム語", speech: ["vi-VN", "vi"] },
  { code: "pt", label: "Português", ja: "ポルトガル語", speech: ["pt-BR", "pt-PT", "pt"] },
  { code: "es", label: "Español", ja: "スペイン語", speech: ["es-ES", "es-MX", "es-US", "es"] },
  { code: "id", label: "Bahasa Indonesia", ja: "インドネシア語", speech: ["id-ID", "in-ID", "id"] },
  { code: "th", label: "ไทย", ja: "タイ語", speech: ["th-TH", "th"] },
  { code: "tl", label: "Filipino", ja: "フィリピノ語（タガログ語）", speech: ["fil-PH", "fil", "tl-PH", "tl"] },
  { code: "ne", label: "नेपाली", ja: "ネパール語", speech: ["ne-NP", "ne"] },
  { code: "my", label: "မြန်မာ", ja: "ミャンマー語", speech: ["my-MM", "my"] },
  { code: "km", label: "ខ្មែរ", ja: "クメール語（カンボジア）", speech: ["km-KH", "km"] },
  { code: "si", label: "සිංහල", ja: "シンハラ語（スリランカ）", speech: ["si-LK", "si"] },
  { code: "mn", label: "Монгол", ja: "モンゴル語", speech: ["mn-MN", "mn"] },
  { code: "bn", label: "বাংলা", ja: "ベンガル語", speech: ["bn-BD", "bn-IN", "bn"] },
  { code: "hi", label: "हिन्दी", ja: "ヒンディー語", speech: ["hi-IN", "hi"] },
  { code: "uz", label: "Oʻzbek", ja: "ウズベク語", speech: ["uz-UZ", "uz"] },
  { code: "fr", label: "Français", ja: "フランス語", speech: ["fr-FR", "fr-CA", "fr"] },
  { code: "ru", label: "Русский", ja: "ロシア語", speech: ["ru-RU", "ru"] },
];

export function langInfo(code: string): LangInfo | undefined {
  return LANGS.find((l) => l.code === code);
}

/** 選ぶ欄の表示。日本語以外は「English（英語）」のように日本語名も添える。 */
export function langOptionLabel(l: LangInfo): string {
  return l.code === "ja" ? l.label : `${l.label}（${l.ja}）`;
}

export interface VoiceLike {
  lang: string;
  name: string;
  localService?: boolean;
  default?: boolean;
}

const norm = (t: string) => t.replace(/_/g, "-").toLowerCase();

/** その言語の声を端末の声の中から選ぶ。無ければ null（ボタンを出さない）。 */
export function pickVoice<V extends VoiceLike>(voices: V[], code: string): V | null {
  const info = langInfo(code);
  if (!info || !voices?.length) return null;
  for (const tag of info.speech) {
    const t = norm(tag);
    const hits = voices.filter((v) => {
      const vl = norm(v.lang || "");
      return vl === t || vl.startsWith(`${t}-`);
    });
    if (hits.length) {
      // 端末の中にある声（通信なしでも話せる）→ 既定の声 → 最初の声 の順
      return hits.find((v) => v.localService) ?? hits.find((v) => v.default) ?? hits[0];
    }
  }
  return null;
}

/** 声が無いときに出す言葉（ボタンの代わり）。 */
export function noVoiceMessage(code: string): string {
  const name = langInfo(code)?.ja ?? "この言語";
  return `この端末には${name}の読み上げの声がありません。文字でご確認ください（端末の設定で声を足すと読み上げられます）。`;
}

/** ブラウザが読み上げに対応していないときの言葉。 */
export const SPEECH_UNSUPPORTED = "この端末（ブラウザ）は読み上げに対応していません。文字でご確認ください。";

/** Markdown の記号を外して、読み上げる文にする。 */
export function plainForSpeech(md?: string | null): string {
  if (!md) return "";
  return md
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*_`#>|~]/g, "")
    .replace(/^\s*[-+]\s+/gm, "")
    .replace(/[❶-❿⓫-⓴①-⑳★⚠🔴⚡🎯]/gu, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** 手順1つを読み上げる文：番号・題名・説明・操作・注意（無いものは飛ばす）。 */
export function stepSpeechText(s: {
  no?: string | null;
  title?: string | null;
  description?: string | null;
  opBox?: string | null;
  safety?: string | null;
}): string {
  const parts = [
    s.no ? `${s.no}.` : "",
    plainForSpeech(s.title),
    plainForSpeech(s.description),
    plainForSpeech(s.opBox),
    plainForSpeech(s.safety),
  ].filter(Boolean);
  return parts.join(" ").replace(/\s+/g, " ").trim();
}
