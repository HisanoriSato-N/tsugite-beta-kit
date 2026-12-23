"use client";

import { useCallback, useRef, useState } from "react";

interface UploadDropzoneProps {
  file: File | null;
  onFile: (file: File | null) => void;
  disabled?: boolean;
}

function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(1024));
  return `${(bytes / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

export default function UploadDropzone({
  file,
  onFile,
  disabled,
}: UploadDropzoneProps) {
  const [dragOver, setDragOver] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const pick = useCallback(
    (files: FileList | null) => {
      if (!files || files.length === 0) return;
      const f = files[0];
      if (!f.type.startsWith("video/") && !/\.(mp4|mov|m4v|webm|mkv|avi)$/i.test(f.name)) {
        alert("動画ファイル（mp4 / mov / webm など）を選択してください。");
        return;
      }
      onFile(f);
    },
    [onFile],
  );

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        aria-disabled={disabled}
        onClick={() => !disabled && inputRef.current?.click()}
        onKeyDown={(e) => {
          if ((e.key === "Enter" || e.key === " ") && !disabled)
            inputRef.current?.click();
        }}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (!disabled) pick(e.dataTransfer.files);
        }}
        className={[
          "flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-12 text-center transition",
          dragOver
            ? "border-opbox-bar bg-opbox-bg"
            : "border-slate-300 bg-white hover:border-opbox-bar",
          disabled ? "cursor-not-allowed opacity-60" : "",
        ].join(" ")}
      >
        <div className="text-4xl">🎞️</div>
        {file ? (
          <div className="mt-3">
            <p className="font-bold text-heading">{file.name}</p>
            <p className="mt-1 text-sm text-slate-500">
              {formatBytes(file.size)}
            </p>
            <button
              type="button"
              className="mt-2 inline-flex min-h-[48px] items-center text-sm text-link underline"
              onClick={(e) => {
                e.stopPropagation();
                onFile(null);
                if (inputRef.current) inputRef.current.value = "";
              }}
            >
              ファイルを変更
            </button>
          </div>
        ) : (
          <div className="mt-3">
            <p className="font-bold text-heading">
              作業動画をドラッグ＆ドロップ
            </p>
            <p className="mt-1 text-sm text-slate-500">
              またはクリックして選択（mp4 / mov / webm、最大 8GB 程度）
            </p>
          </div>
        )}
        <input
          ref={inputRef}
          type="file"
          accept="video/*,.mp4,.mov,.m4v,.webm,.mkv,.avi"
          className="hidden"
          disabled={disabled}
          onChange={(e) => pick(e.target.files)}
        />
      </div>
    </div>
  );
}
