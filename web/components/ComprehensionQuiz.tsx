"use client";

import { useMemo, useState } from "react";
import type { QuizQuestion, QuizResult } from "@/lib/types";

/** サーバー採点のときは正解・解説を持たない設問が来る（受講者用 API）。 */
type QuizQuestionLike = Pick<QuizQuestion, "question" | "choices"> &
  Partial<Pick<QuizQuestion, "answer_index" | "explanation">>;

interface ComprehensionQuizProps {
  questions: QuizQuestionLike[];
  /**
   * サーバー採点（受講管理 W3）。指定すると「採点する」で回答を送り、
   * 返ってきた正誤・解説を表示する。省略時は今までどおりクライアント採点。
   */
  onSubmit?: (answers: number[]) => Promise<QuizResult>;
  /** true なら onSubmit の結果だけで採点表示する（設問に正解が含まれない前提）。 */
  serverGraded?: boolean;
}

const PASS_RATE = 0.8;

/**
 * 理解度チェック。
 * - 各設問の選択肢をラジオで選び「採点する」で純クライアント採点。
 *   serverGraded + onSubmit のときはサーバーで採点し、その結果を表示する（受講管理）。
 * - 設問ごとに正誤マーク＋解説、全体スコア、80%以上で合格バッジ。
 * - 不合格時は「再挑戦」でリセット。モバイルでタップしやすい行。
 * - 画面用 UI は no-print。印刷時はシンプルな Q&A 一覧を出す。
 */
export default function ComprehensionQuiz({
  questions,
  onSubmit,
  serverGraded = false,
}: ComprehensionQuizProps) {
  // 各設問の選択インデックス（未選択は -1）。
  const [answers, setAnswers] = useState<number[]>(() =>
    questions.map(() => -1),
  );
  const [graded, setGraded] = useState(false);
  const [result, setResult] = useState<QuizResult | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const server = serverGraded && !!onSubmit;

  /** 設問 qi の正解（サーバー採点は結果が返ってから分かる）。 */
  const keyOf = (qi: number): number | undefined =>
    server ? result?.results[qi]?.answer_index : questions[qi]?.answer_index;
  const explanationOf = (qi: number): string =>
    (server ? result?.results[qi]?.explanation : questions[qi]?.explanation) ?? "";

  const clientScore = useMemo(
    () =>
      questions.reduce(
        (acc, q, i) => acc + (answers[i] === q.answer_index ? 1 : 0),
        0,
      ),
    [questions, answers],
  );

  if (questions.length === 0) return null;

  const total = server && result ? result.total : questions.length;
  const score = server ? (result?.score ?? 0) : clientScore;
  const passed = server ? !!result?.passed : score / total >= PASS_RATE;
  const allAnswered = answers.every((a) => a >= 0);

  const grade = async () => {
    if (!server) {
      setGraded(true);
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    try {
      setResult(await onSubmit!(answers));
      setGraded(true);
    } catch (e) {
      setSubmitError(
        e instanceof Error ? e.message.replace(/^API \d+: /, "") : String(e),
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleSelect = (qi: number, ci: number) => {
    if (graded) return;
    setAnswers((prev) => {
      const next = [...prev];
      next[qi] = ci;
      return next;
    });
  };

  const reset = () => {
    setAnswers(questions.map(() => -1));
    setGraded(false);
    setResult(null);
  };

  return (
    <section aria-labelledby="quiz-heading">
      <h2
        id="quiz-heading"
        className="border-b-2 border-slate-200 pb-2 text-xl font-black text-heading"
      >
        ✅ 理解度チェック
      </h2>

      {/* 採点結果サマリ（採点後・画面用） */}
      {graded && (
        <div
          className={`no-print mt-4 flex flex-wrap items-center gap-3 rounded-md border px-4 py-3 ${
            passed
              ? "border-opbox-bar bg-opbox-bg"
              : "border-dangerbox-bar bg-dangerbox-bg"
          }`}
        >
          <span className="text-lg font-black text-heading">
            スコア {score} / {total}
          </span>
          {passed ? (
            <span className="inline-flex items-center rounded bg-opbox-bar px-3 py-1 text-sm font-bold text-white">
              🎉 合格
            </span>
          ) : (
            <span className="inline-flex items-center rounded bg-safety px-3 py-1 text-sm font-bold text-white">
              再挑戦が必要です
            </span>
          )}
        </div>
      )}

      <ol className="no-print mt-4 space-y-5">
        {questions.map((q, qi) => {
          const selected = answers[qi];
          const key = keyOf(qi);
          const isCorrect = selected === key;
          const explanation = explanationOf(qi);
          return (
            <li key={qi} className="card p-4 sm:p-5">
              <p className="flex items-start gap-2 text-sm font-bold text-heading sm:text-base">
                <span className="flex h-6 min-w-6 shrink-0 items-center justify-center rounded bg-opbox-bar px-1.5 text-xs font-black text-white">
                  Q{qi + 1}
                </span>
                <span>{q.question}</span>
                {graded && (
                  <span className="no-print ml-auto shrink-0 text-lg">
                    {isCorrect ? (
                      <span className="text-opbox-bar">○ 正解</span>
                    ) : (
                      <span className="text-safety">× 不正解</span>
                    )}
                  </span>
                )}
              </p>

              <div className="mt-3 space-y-2">
                {q.choices.map((choice, ci) => {
                  const checked = selected === ci;
                  const showAnswer = graded && ci === key;
                  const showWrong = graded && checked && ci !== key;
                  return (
                    <label
                      key={ci}
                      className={`flex min-h-[44px] cursor-pointer items-center gap-3 rounded-md border px-3 py-2 text-sm transition ${
                        showAnswer
                          ? "border-opbox-bar bg-opbox-bg"
                          : showWrong
                            ? "border-dangerbox-bar bg-dangerbox-bg"
                            : checked
                              ? "border-opbox-bar bg-slate-50"
                              : "border-slate-200 bg-white hover:bg-slate-50"
                      } ${graded ? "cursor-default" : ""}`}
                    >
                      <input
                        type="radio"
                        name={`quiz-q${qi}`}
                        checked={checked}
                        disabled={graded}
                        onChange={() => handleSelect(qi, ci)}
                        className="h-5 w-5 shrink-0 accent-opbox-bar"
                      />
                      <span className="text-slate-700">{choice}</span>
                      {showAnswer && (
                        <span className="ml-auto text-xs font-bold text-opbox-bar">
                          正解
                        </span>
                      )}
                    </label>
                  );
                })}
              </div>

              {graded && explanation && (
                <div className="op-box mt-3">
                  <p className="mb-1 font-bold text-opbox-bar">解説</p>
                  <p className="whitespace-pre-wrap text-slate-700">
                    {explanation}
                  </p>
                </div>
              )}
            </li>
          );
        })}
      </ol>

      {/* 操作ボタン（画面用） */}
      <div className="no-print mt-5 flex flex-wrap items-center gap-3">
        {!graded ? (
          <button
            type="button"
            onClick={() => {
              grade().catch(() => undefined);
            }}
            disabled={!allAnswered || submitting}
            className="btn-primary min-h-[44px] w-full justify-center sm:w-auto"
          >
            {submitting ? "採点しています…" : "採点する"}
          </button>
        ) : (
          <button
            type="button"
            onClick={reset}
            className="btn-secondary min-h-[44px] w-full justify-center sm:w-auto"
          >
            🔄 再挑戦する
          </button>
        )}
        {!graded && !allAnswered && (
          <span className="text-xs text-slate-400">
            すべての設問に回答すると採点できます。
          </span>
        )}
        {submitError && (
          <span className="text-xs text-safety">{submitError}</span>
        )}
      </div>

      {/* 印刷用：解答付き Q&A 一覧（サーバー採点では正解を持たないので出さない） */}
      {!server && (
      <div className="print-only mt-4 hidden space-y-3 text-sm">
        {questions.map((q, qi) => (
          <div key={qi}>
            <p className="font-bold">
              Q{qi + 1}. {q.question}
            </p>
            <ul className="ml-4 list-disc">
              {q.choices.map((c, ci) => (
                <li key={ci}>
                  {ci === q.answer_index ? "【正解】" : ""}
                  {c}
                </li>
              ))}
            </ul>
            {q.explanation && <p>解説: {q.explanation}</p>}
          </div>
        ))}
      </div>
      )}
    </section>
  );
}
