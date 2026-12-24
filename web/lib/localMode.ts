// 手元モード。1台のパソコンの中だけで、ログインなしで使う。
// api の環境変数 TSUGITE_LOCAL_MODE=1 と同じものを、ビルドのときに NEXT_PUBLIC_TSUGITE_LOCAL_MODE で受ける
// （docker-compose.yml が同じ値を渡す）。オフ（既定）のときは、どの画面も今までどおり。
// - ログイン・会社の登録・メンバー・役割の画面と、401 からログイン画面への案内、右上の「ログイン」を出さない。
// - api は全部の要求を「このパソコンの人」（管理者）として扱うので、画面は「ログイン済み」として動く。

/** 1・true・yes・on をオンとみなす（api の local_mode.enabled と同じ）。 */
export function isOn(value: string | undefined | null): boolean {
  return ["1", "true", "yes", "on"].includes(String(value ?? "").trim().toLowerCase());
}

export const LOCAL_MODE = isOn(process.env.NEXT_PUBLIC_TSUGITE_LOCAL_MODE);

/** 手元モードで送る印（api は手元モードではトークンを見ない）。 */
export const LOCAL_TOKEN = "local-mode";

/** api から本物を受け取るまでの「このパソコンの人」（api の app/local_mode.py と同じ値）。 */
export const LOCAL_ME = {
  user_id: "7e5a1c00-0000-4000-8000-0000000a11ce",
  display_name: "このパソコンの人",
  email: "local@tsugite.invalid",
  role: "admin" as const,
  role_label: "管理者",
  tenant_id: "7e5a1c00-0000-4000-8000-00000000c0de",
  tenant_name: "このパソコン",
  local_mode: true,
};

export const LOCAL_NOTICE = "ログインは要りません。このパソコンの中だけで動きます。";
export const LOCAL_SHARED_PC_NOTICE =
  "同じパソコンを使う人は、誰でも全部のマニュアル・データを見たり直したりできます。";
