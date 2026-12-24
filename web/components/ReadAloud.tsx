"use client";

// 読み上げ。端末（ブラウザ）の標準の読み上げ（Web Speech API）を使う。費用は0円・通信なしでも動く声が多い。
// 選んだ言語の声が端末に無いときは、ボタンを出さずに分かる言葉で伝える。

import { useCallback, useEffect, useRef, useState } from "react";
import { noVoiceMessage, pickVoice, SPEECH_UNSUPPORTED } from "@/lib/languages";

export interface ReadAloud {
  /** 端末が読み上げに対応しているか（声の一覧を読む前は null） */
  supported: boolean | null;
  /** 選んだ言語の声（無ければ null） */
  voice: SpeechSynthesisVoice | null;
  /** 声の一覧を読み終えたか（読み終える前に「声がありません」と言わない） */
  ready: boolean;
  /** 読んでいる文の番号（読んでいなければ null） */
  speakingIndex: number | null;
  speak: (texts: string[], start?: number) => void;
  stop: () => void;
}

export function useReadAloud(lang: string): ReadAloud {
  const [supported, setSupported] = useState<boolean | null>(null);
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [ready, setReady] = useState(false);
  const [speakingIndex, setSpeakingIndex] = useState<number | null>(null);
  const runRef = useRef(0);

  useEffect(() => {
    const synth = typeof window !== "undefined" ? window.speechSynthesis : undefined;
    if (!synth || typeof SpeechSynthesisUtterance === "undefined") {
      setSupported(false);
      setReady(true);
      return;
    }
    setSupported(true);
    const load = () => {
      const v = synth.getVoices();
      setVoices(v);
      if (v.length) setReady(true);
    };
    load();
    synth.addEventListener?.("voiceschanged", load);
    // 声の一覧が来ない端末もある。少し待っても空なら「声が無い」として扱う
    const t = window.setTimeout(() => setReady(true), 1500);
    return () => {
      synth.removeEventListener?.("voiceschanged", load);
      window.clearTimeout(t);
    };
  }, []);

  const voice = pickVoice(voices, lang);

  const stop = useCallback(() => {
    runRef.current += 1;
    try {
      window.speechSynthesis?.cancel();
    } catch {
      /* noop */
    }
    setSpeakingIndex(null);
  }, []);

  // 言語を変えた・画面を離れたら止める
  useEffect(() => stop, [lang, stop]);

  const speak = useCallback(
    (texts: string[], start = 0) => {
      const synth = window.speechSynthesis;
      if (!synth || !voice) return;
      stop();
      const run = runRef.current;
      const next = (i: number) => {
        if (run !== runRef.current) return;
        if (i >= texts.length) {
          setSpeakingIndex(null);
          return;
        }
        const text = texts[i];
        if (!text) return next(i + 1);
        const u = new SpeechSynthesisUtterance(text);
        u.voice = voice;
        u.lang = voice.lang;
        u.rate = 0.95;
        u.onend = () => next(i + 1);
        u.onerror = () => {
          if (run === runRef.current) setSpeakingIndex(null);
        };
        setSpeakingIndex(i);
        synth.speak(u);
      };
      next(start);
    },
    [voice, stop],
  );

  return { supported, voice, ready, speakingIndex, speak, stop };
}

/** 画面の上に置く「はじめから読み上げる／止める」。声が無いときはボタンを出さずに言葉で伝える。 */
export function ReadAloudBar({ lang, ra, texts }: { lang: string; ra: ReadAloud; texts: string[] }) {
  if (ra.supported === null || !ra.ready) return null;
  if (!ra.supported) {
    return (
      <p className="no-print text-xs text-slate-500" data-testid="speech-unsupported">
        🔇 {SPEECH_UNSUPPORTED}
      </p>
    );
  }
  if (!ra.voice) {
    return (
      <p className="no-print rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-600" data-testid="speech-no-voice">
        🔇 {noVoiceMessage(lang)}
      </p>
    );
  }
  const speaking = ra.speakingIndex != null;
  return (
    <div className="no-print flex flex-wrap items-center gap-2" data-testid="read-aloud">
      {speaking ? (
        <button
          type="button"
          onClick={ra.stop}
          className="inline-flex min-h-[48px] items-center rounded-xl border-2 border-safety bg-white px-4 text-sm font-bold text-safety"
        >
          ⏹ 読み上げを止める
        </button>
      ) : (
        <button
          type="button"
          onClick={() => ra.speak(texts, 0)}
          disabled={texts.length === 0}
          className="inline-flex min-h-[48px] items-center rounded-xl border-2 border-brand-ink bg-white px-4 text-sm font-bold text-heading hover:bg-slate-50 disabled:opacity-50"
        >
          🔊 手順を読み上げる
        </button>
      )}
      {speaking && (
        <span className="text-xs font-bold text-opbox-bar">
          手順 {(ra.speakingIndex ?? 0) + 1} / {texts.length} を読んでいます
        </span>
      )}
      <span className="text-[11px] text-slate-400">端末の声で読み上げます（{ra.voice.name}）</span>
    </div>
  );
}
