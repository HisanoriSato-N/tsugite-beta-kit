# db — スキーマ

`schema.sql` は `docker-compose.yml` の `db` サービス初回起動時に
`/docker-entrypoint-initdb.d` 経由で自動適用されます。

手動適用:

```bash
psql "$DATABASE_URL" -f db/schema.sql
```

階層: `projects → videos → jobs → manuals → manual_sections → manual_steps → frames → annotations`、
`manuals → glossary_terms`。カラム名・enum 値はワーカー / API の ORM と一致させること
（`docs/CONVENTIONS.md` 参照）。
