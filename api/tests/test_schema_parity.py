"""スキーマ整合テスト（W11）。

DB 変更は4か所（db/schema.sql・db/migrations/0NN_*.sql・bootstrap._DDL・db.py の ORM）を
同じコミットでそろえる決まり（設計書 §1.2）。人の目では漏れるので機械で確かめる。

- migrations の列は ``bootstrap._DDL`` にもある。006 以降は各文（コメント除去・空白正規化）が
  ``_DDL`` にそのまま含まれる（設計書 §2 W11-4）。
- ORM の全テーブル・全列が ``db/schema.sql`` に出てくる（CREATE TABLE ブロックか ADD COLUMN）。
- ``_DDL`` が作るテーブルは、ORM の全列を ``_DDL`` 自身でも持つ（起動時マイグレーションの漏れ防止）。
- ``_DDL`` と migrations は追加のみ（DROP / ALTER COLUMN / TYPE 変更 / RENAME を含まない）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_SQL = ROOT / "db" / "schema.sql"
MIGRATIONS_DIR = ROOT / "db" / "migrations"

_FORBIDDEN = [
    re.compile(r"\bDROP\b", re.I),
    re.compile(r"\bALTER\s+COLUMN\b", re.I),
    re.compile(r"\bRENAME\b", re.I),
    re.compile(r"\bSET\s+DATA\s+TYPE\b|\bTYPE\s+\w+\s+USING\b", re.I),
]


# 追加のみの決まりの、名指しの例外（理由つき）。ほかの DROP は今までどおり落ちる。
# 019: 社員番号の一意を「全体」から「会社の中」へ置き換えるため、古い索引だけを外す（行・列は消さない）。
#      会社の中の一意（uq_learners_tenant_code）を先に作る順番にしてあり、途中で止まっても重なりは防げる。
_ALLOWED_DROPS = {"DROP INDEX IF EXISTS uq_learners_code"}
# 019 で置き換えたため、起動時の DDL にはもう入れない 009 の文（毎回作って外すのを避ける）
_REPLACED_STATEMENTS = {"CREATE UNIQUE INDEX IF NOT EXISTS uq_learners_code ON learners(code)"}


def _without_allowed_drops(sql: str) -> str:
    for stmt in _ALLOWED_DROPS:
        sql = sql.replace(stmt, "")
    return sql


def _strip_comments(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _norm(sql: str) -> str:
    """空白（改行・連続スペース）を1つに、括弧・カンマ前後の空白を除いて比べやすくする。"""
    s = re.sub(r"\s+", " ", sql).strip()
    s = re.sub(r"\s*([(),;])\s*", r"\1", s)
    return s


def _statements(sql: str) -> list[str]:
    return [_norm(s) for s in _strip_comments(sql).split(";") if s.strip()]


def _ddl() -> str:
    from app import bootstrap

    return bootstrap._DDL


def _columns_by_table(sql: str) -> dict[str, set[str]]:
    """CREATE TABLE ブロックと ADD COLUMN から {テーブル: {列名}} を作る。"""
    sql = _strip_comments(sql)
    out: dict[str, set[str]] = {}
    for m in re.finditer(
        r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\n\);", sql, re.S | re.I
    ):
        cols = out.setdefault(m.group(1), set())
        for line in m.group(2).splitlines():
            tok = line.strip().split()
            if not tok:
                continue
            word = tok[0].strip(",")
            if word.upper() in {"UNIQUE", "PRIMARY", "CHECK", "CONSTRAINT", "FOREIGN"}:
                continue
            if re.fullmatch(r"[a-z_][a-z0-9_]*", word):
                cols.add(word)
    for m in re.finditer(
        r"ALTER TABLE\s+(\w+)\s+ADD COLUMN IF NOT EXISTS\s+(\w+)", sql, re.I
    ):
        out.setdefault(m.group(1), set()).add(m.group(2))
    return out


def _migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))


def test_migration_files_exist_and_numbered_without_gaps():
    files = _migration_files()
    assert files, "db/migrations に migration がありません"
    nums = [int(f.name[:3]) for f in files]
    assert nums == list(range(1, len(nums) + 1)), f"番号の欠け・重複: {nums}"


# 001〜005 は W11 以前のもの。bootstrap._DDL では locations の CREATE に 004 の x/y を
# 先に含めているなど文面が完全一致しないため、列の集合で比べる。006 以降は文面ごと一致させる。
_VERBATIM_FROM = 6


@pytest.mark.parametrize("path", _migration_files(), ids=lambda p: p.name)
def test_migration_tables_and_columns_are_in_bootstrap_ddl(path):
    ddl = _columns_by_table(_ddl())
    problems = [
        f"{table}.{col}"
        for table, cols in _columns_by_table(path.read_text(encoding="utf-8")).items()
        for col in cols
        if col not in ddl.get(table, set())
    ]
    assert not problems, f"{path.name} の列が bootstrap._DDL にありません: {problems}"


def test_migration_statements_are_in_bootstrap_ddl():
    ddl = _norm(_strip_comments(_ddl()))
    problems: list[str] = []
    for path in _migration_files():
        if int(path.name[:3]) < _VERBATIM_FROM:
            continue
        problems += [
            f"{path.name}: {s[:80]}"
            for s in _statements(path.read_text(encoding="utf-8"))
            if s not in ddl and s not in {_norm(x) for x in _REPLACED_STATEMENTS}
        ]
    assert not problems, f"migration の文が bootstrap._DDL にありません: {problems}"


def test_parity_checker_detects_drift():
    """検査そのものが効いていることを確かめる（列の欠けと文面の違いを検出できる）。"""
    a = _columns_by_table("CREATE TABLE IF NOT EXISTS t (\n    id UUID,\n    name TEXT\n);\n")
    b = _columns_by_table("ALTER TABLE t ADD COLUMN IF NOT EXISTS memo TEXT;")
    assert a == {"t": {"id", "name"}}
    assert b == {"t": {"memo"}}
    assert _norm("CREATE  INDEX IF NOT EXISTS i ON t ( c );") == _norm(
        "CREATE INDEX IF NOT EXISTS i ON t(c);"
    )


def test_bootstrap_ddl_statements_are_idempotent():
    for stmt in _statements(_without_allowed_drops(_ddl())):
        assert re.match(
            r"(CREATE (TABLE|INDEX|UNIQUE INDEX|EXTENSION) IF NOT EXISTS|ALTER TABLE \w+ ADD COLUMN IF NOT EXISTS)",
            stmt,
            re.I,
        ), f"bootstrap._DDL: 冪等でない文があります: {stmt[:80]}"


@pytest.mark.parametrize("path", _migration_files(), ids=lambda p: p.name)
def test_migrations_are_additive_only(path):
    body = _without_allowed_drops(_strip_comments(path.read_text(encoding="utf-8")))
    for pat in _FORBIDDEN:
        assert not pat.search(body), f"{path.name} に追加以外の変更があります: {pat.pattern}"
    for stmt in _statements(body):
        assert re.match(
            r"(CREATE (TABLE|INDEX|UNIQUE INDEX|EXTENSION) IF NOT EXISTS|ALTER TABLE \w+ ADD COLUMN IF NOT EXISTS)",
            stmt,
            re.I,
        ), f"{path.name}: 冪等でない文があります: {stmt[:80]}"


def test_bootstrap_ddl_is_additive_only():
    body = _without_allowed_drops(_strip_comments(_ddl()))
    for pat in _FORBIDDEN:
        assert not pat.search(body), f"bootstrap._DDL に追加以外の変更があります: {pat.pattern}"


def test_orm_tables_and_columns_are_in_schema_sql():
    from app.db import Base

    schema = _columns_by_table(SCHEMA_SQL.read_text(encoding="utf-8"))
    problems: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name not in schema:
            problems.append(f"テーブル {table.name} が schema.sql にない")
            continue
        for col in table.columns:
            if col.name not in schema[table.name]:
                problems.append(f"{table.name}.{col.name} が schema.sql にない")
    assert not problems, problems


def test_bootstrap_ddl_tables_have_all_orm_columns():
    from app.db import Base

    ddl = _columns_by_table(_ddl())
    assert ddl, "bootstrap._DDL からテーブルを読めません"
    problems: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name not in ddl:
            continue  # マニュアル系は schema.sql（初回 init）だけで作る
        for col in table.columns:
            if col.name not in ddl[table.name]:
                problems.append(f"{table.name}.{col.name} が bootstrap._DDL にない")
    assert not problems, problems


def test_schema_sql_has_migration_tables():
    schema = _columns_by_table(SCHEMA_SQL.read_text(encoding="utf-8"))
    problems: list[str] = []
    for path in _migration_files():
        for table, cols in _columns_by_table(path.read_text(encoding="utf-8")).items():
            for col in cols:
                if col not in schema.get(table, set()):
                    problems.append(f"{path.name}: {table}.{col} が schema.sql にない")
    assert not problems, problems


def test_only_the_named_drop_is_allowed():
    """名指しの例外は 019 の1文だけ。ほかの DROP は今までどおり落ちる（例外が広がらない）。"""
    assert _without_allowed_drops("DROP INDEX IF EXISTS uq_learners_code;") == ";"
    other = _without_allowed_drops("DROP INDEX IF EXISTS idx_centers_tenant;")
    assert any(p.search(other) for p in _FORBIDDEN)
    body = (MIGRATIONS_DIR / "019_tenant_ops_learning.sql").read_text(encoding="utf-8")
    stmts = _statements(body)
    # 会社の中の一意を作ってから、全体の一意を外す（途中で止まっても重なりを防ぐ索引が残る）
    create = next(i for i, x in enumerate(stmts) if "uq_learners_tenant_code" in x)
    drop = next(i for i, x in enumerate(stmts) if x.startswith("DROP INDEX"))
    assert create < drop
