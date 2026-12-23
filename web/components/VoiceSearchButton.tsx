"use client";

// 声で探す（案5 ④）。ブラウザの音声認識（Web Speech API）を使う。外部の有料 API は使わない。
// 使えないブラウザでは何も出さない（文字の検索はそのまま使える）。
import { useEffect, useRef, useState } from "react";

type Rec = {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onend: (() => void) | null;
  onerror: (() => void) | null;
  start: () => void;
  stop: () => void;
};

function getRecognition(): (new () => Rec) | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: new () => Rec; webkitSpeechRecognition?: new () => Rec };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export default function VoiceSearchButton({ onText, className = "" }: { onText: (text: string) => void; className?: string }) {
  const [supported, setSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const recRef = useRef<Rec | null>(null);

  useEffect(() => setSupported(getRecognition() != null), []);

  if (!supported) return null;

  const toggle = () => {
    if (listening) {
      recRef.current?.stop();
      return;
    }
    const R = getRecognition();
    if (!R) return;
    const rec = new R();
    rec.lang = "ja-JP";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    rec.onresult = (e) => {
      const text = e.results[0]?.[0]?.transcript?.trim();
      if (text) onText(text.replace(/[。、．，]$/u, ""));
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    rec.start();
  };

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={listening ? "声の検索を止める" : "声で探す"}
      aria-pressed={listening}
      className={`inline-flex min-h-[56px] min-w-[56px] items-center justify-center rounded-xl text-2xl ${
        listening ? "bg-brand-orange text-black" : "bg-slate-100 text-heading hover:bg-slate-200"
      } ${className}`}
    >
      {listening ? "⏺" : "🎤"}
    </button>
  );
}
