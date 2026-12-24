// ログインが要るページ（ログイン必須化）。ログインしていなければログイン画面へ案内し、ログイン後にここへ戻る。
import RequireLogin from "@/components/RequireLogin";

export default function Layout({ children }: { children: React.ReactNode }) {
  return <RequireLogin>{children}</RequireLogin>;
}
