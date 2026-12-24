# 中で使っている他社のソフトウェア

TSUGITE β版の利用条件は [`LICENSE`](LICENSE) です。下の他社のソフトウェアには、それぞれのライセンスが適用されます。
このキットには部品そのものは入っておらず、起動の準備のときに、それぞれの配布元からお使いのパソコンに取り込まれます。
2026-12-24 に、版を固定したファイル（`constraints.txt`・`package-lock.json`）をもとに、PyPI と npm の公開情報から作りました。

## 主なもの
| ソフトウェア | ライセンス |
|---|---|
| FastAPI・Next.js・React | MIT |
| faster-whisper（文字起こし） | MIT（モデル Whisper も MIT） |
| WeasyPrint（PDF） | BSD-3-Clause |
| Tesseract OCR | Apache-2.0 |
| FFmpeg（Debian 版） | LGPL / GPL |
| Noto Sans CJK（フォント） | SIL Open Font License 1.1 |
| PostgreSQL | PostgreSQL License |
| Redis（7 系の Docker イメージ） | 版により BSD-3-Clause または RSALv2/SSPL（自社のパソコンで使う分には制限なし） |
| Anthropic Python SDK | MIT |

## Python の部品（88）
| 名前 | 版 | ライセンス |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anthropic | 0.40.0 | MIT License |
| anyio | 4.16.0 | MIT |
| async-timeout | 5.0.1 | Apache Software License |
| av | 12.3.0 | BSD License |
| boto3 | 1.35.71 | Apache Software License |
| botocore | 1.35.99 | Apache Software License |
| brotli | 1.2.1 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| cssselect2 | 0.10.1 | BSD License |
| ctranslate2 | 4.9.4 | MIT |
| distro | 1.9.0 | Apache Software License |
| et-xmlfile | 2.0.0 | MIT License |
| fastapi | 0.115.5 | MIT License |
| faster-whisper | 1.0.3 | MIT License |
| filelock | 4.7.0 | MIT |
| flatbuffers | 26.12.11 | Apache 2.0 |
| fonttools | 4.53.1 | MIT License |
| fsspec | 2026.9.0 | BSD-3-Clause |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.2 | Apache-2.0 |
| html5lib | 1.1 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| huggingface-hub | 2.8.0 | Apache Software License |
| idna | 3.22 | BSD-3-Clause |
| jinja2 | 3.1.4 | BSD License |
| jiter | 0.21.0 | MIT |
| jmespath | 1.1.0 | MIT License |
| lxml | 6.2.1 | BSD-3-Clause |
| markdown | 3.7 | BSD License |
| markupsafe | 3.0.4 | BSD-3-Clause |
| numpy | 1.26.4 | BSD License |
| onnxruntime | 1.32.0 | MIT License |
| opencv-python-headless | 4.10.0.84 | Apache Software License |
| openpyxl | 3.1.5 | MIT License |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pillow | 10.4.0 | Historical Permission Notice and Disclaimer (HPND) |
| pillow | 13.0.0 | MIT-CMU |
| protobuf | 7.37.1 | BSD-3-Clause |
| psycopg2-binary | 2.9.10 | GNU Library or Lesser General Public License (LGPL) |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pydyf | 0.10.0 | BSD License |
| pypdfium2 | 5.16.0 | BSD-3-Clause, Apache-2.0, dependency licenses |
| pyphen | 0.19.0 | GPL-2.0-or-later OR LGPL-2.1-or-later OR MPL-1.1 |
| pypng | 0.20220715.0 | MIT License |
| pytesseract | 0.3.13 | Apache Software License |
| python-dateutil | 2.9.0.post0 | Apache Software License / BSD License |
| python-docx | 1.2.0 | MIT License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.17 | Apache Software License |
| python-pptx | 1.0.2 | MIT License |
| pyyaml | 6.0.2 | MIT License |
| pyyaml | 6.0.5 | MIT License |
| qrcode | 7.4.2 | BSD License |
| redis | 5.2.0 | MIT License |
| requests | 2.34.2 | Apache Software License |
| rq | 2.0.0 | BSD License |
| s3transfer | 0.10.4 | Apache Software License |
| six | 1.17.0 | MIT License |
| sniffio | 1.3.1 | Apache Software License / MIT License |
| sqlalchemy | 2.0.36 | MIT License |
| sse-starlette | 2.1.3 | BSD License |
| starlette | 0.41.3 | BSD License |
| tinycss2 | 1.5.1 | BSD License |
| tokenizers | 0.23.3 | Apache Software License |
| tqdm | 4.70.2 | MPL-2.0 AND MIT |
| truststore | 0.10.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| urllib3 | 2.8.1 | MIT |
| uvicorn | 0.32.1 | BSD License |
| uvloop | 0.24.0 | Apache Software License / MIT License |
| watchfiles | 1.3.0 | MIT License |
| weasyprint | 62.3 | BSD License |
| webencodings | 0.6.1 | BSD License |
| websockets | 17.4 | BSD-3-Clause |
| xlsxwriter | 3.3.7 | BSD-2-Clause |
| zopfli | 0.4.3 | Apache Software License |

## 画面の部品（134。開発用を除く）
| 名前 | 版 | ライセンス |
|---|---|---|
| @next/env | 14.2.33 | MIT |
| @next/swc-darwin-arm64 | 14.2.33 | MIT |
| @next/swc-darwin-x64 | 14.2.33 | MIT |
| @next/swc-linux-arm64-gnu | 14.2.33 | MIT |
| @next/swc-linux-arm64-musl | 14.2.33 | MIT |
| @next/swc-linux-x64-gnu | 14.2.33 | MIT |
| @next/swc-linux-x64-musl | 14.2.33 | MIT |
| @next/swc-win32-arm64-msvc | 14.2.33 | MIT |
| @next/swc-win32-ia32-msvc | 14.2.33 | MIT |
| @next/swc-win32-x64-msvc | 14.2.33 | MIT |
| @swc/counter | 0.1.3 | Apache-2.0 |
| @swc/helpers | 0.5.5 | Apache-2.0 |
| @types/debug | 4.1.13 | MIT |
| @types/estree | 1.0.9 | MIT |
| @types/estree-jsx | 1.0.5 | MIT |
| @types/hast | 3.0.5 | MIT |
| @types/mdast | 4.0.4 | MIT |
| @types/ms | 2.1.0 | MIT |
| @types/prop-types | 15.7.15 | MIT |
| @types/react | 18.3.3 | MIT |
| @types/unist | 2.0.11 | MIT |
| @types/unist | 3.0.3 | MIT |
| @ungap/structured-clone | 1.3.2 | ISC |
| bail | 2.0.2 | MIT |
| busboy | 1.6.0 | MIT |
| caniuse-lite | 1.0.30001799 | CC-BY-4.0 |
| ccount | 2.0.1 | MIT |
| character-entities | 2.0.2 | MIT |
| character-entities-html4 | 2.1.0 | MIT |
| character-entities-legacy | 3.0.0 | MIT |
| character-reference-invalid | 2.0.1 | MIT |
| client-only | 0.0.1 | MIT |
| comma-separated-tokens | 2.0.3 | MIT |
| csstype | 3.2.3 | MIT |
| debug | 4.4.3 | MIT |
| decode-named-character-reference | 1.3.0 | MIT |
| dequal | 2.0.3 | MIT |
| devlop | 1.1.0 | MIT |
| escape-string-regexp | 5.0.0 | MIT |
| estree-util-is-identifier-name | 3.0.0 | MIT |
| extend | 3.0.2 | MIT |
| graceful-fs | 4.2.11 | ISC |
| hast-util-to-jsx-runtime | 2.3.6 | MIT |
| hast-util-whitespace | 3.0.0 | MIT |
| html-url-attributes | 3.0.1 | MIT |
| inline-style-parser | 0.2.7 | MIT |
| is-alphabetical | 2.0.1 | MIT |
| is-alphanumerical | 2.0.1 | MIT |
| is-decimal | 2.0.1 | MIT |
| is-hexadecimal | 2.0.1 | MIT |
| is-plain-obj | 4.1.0 | MIT |
| js-tokens | 4.0.0 | MIT |
| longest-streak | 3.1.0 | MIT |
| loose-envify | 1.4.0 | MIT |
| markdown-table | 3.0.4 | MIT |
| mdast-util-find-and-replace | 3.0.2 | MIT |
| mdast-util-from-markdown | 2.0.3 | MIT |
| mdast-util-gfm | 3.1.0 | MIT |
| mdast-util-gfm-autolink-literal | 2.0.1 | MIT |
| mdast-util-gfm-footnote | 2.1.0 | MIT |
| mdast-util-gfm-strikethrough | 2.0.0 | MIT |
| mdast-util-gfm-table | 2.0.0 | MIT |
| mdast-util-gfm-task-list-item | 2.0.0 | MIT |
| mdast-util-mdx-expression | 2.0.1 | MIT |
| mdast-util-mdx-jsx | 3.2.0 | MIT |
| mdast-util-mdxjs-esm | 2.0.1 | MIT |
| mdast-util-newline-to-break | 2.0.0 | MIT |
| mdast-util-phrasing | 4.1.0 | MIT |
| mdast-util-to-hast | 13.2.1 | MIT |
| mdast-util-to-markdown | 2.1.2 | MIT |
| mdast-util-to-string | 4.0.0 | MIT |
| micromark | 4.0.2 | MIT |
| micromark-core-commonmark | 2.0.3 | MIT |
| micromark-extension-gfm | 3.0.0 | MIT |
| micromark-extension-gfm-autolink-literal | 2.1.0 | MIT |
| micromark-extension-gfm-footnote | 2.1.0 | MIT |
| micromark-extension-gfm-strikethrough | 2.1.0 | MIT |
| micromark-extension-gfm-table | 2.1.1 | MIT |
| micromark-extension-gfm-tagfilter | 2.0.0 | MIT |
| micromark-extension-gfm-task-list-item | 2.1.0 | MIT |
| micromark-factory-destination | 2.0.1 | MIT |
| micromark-factory-label | 2.0.1 | MIT |
| micromark-factory-space | 2.0.1 | MIT |
| micromark-factory-title | 2.0.1 | MIT |
| micromark-factory-whitespace | 2.0.1 | MIT |
| micromark-util-character | 2.1.1 | MIT |
| micromark-util-chunked | 2.0.1 | MIT |
| micromark-util-classify-character | 2.0.1 | MIT |
| micromark-util-combine-extensions | 2.0.1 | MIT |
| micromark-util-decode-numeric-character-reference | 2.0.2 | MIT |
| micromark-util-decode-string | 2.0.1 | MIT |
| micromark-util-encode | 2.0.1 | MIT |
| micromark-util-html-tag-name | 2.0.1 | MIT |
| micromark-util-normalize-identifier | 2.0.1 | MIT |
| micromark-util-resolve-all | 2.0.1 | MIT |
| micromark-util-sanitize-uri | 2.0.1 | MIT |
| micromark-util-subtokenize | 2.1.0 | MIT |
| micromark-util-symbol | 2.0.1 | MIT |
| micromark-util-types | 2.0.2 | MIT |
| ms | 2.1.3 | MIT |
| nanoid | 3.3.15 | MIT |
| next | 14.2.33 | MIT |
| parse-entities | 4.0.2 | MIT |
| picocolors | 1.1.1 | ISC |
| postcss | 8.4.31 | MIT |
| property-information | 7.2.0 | MIT |
| react | 18.3.1 | MIT |
| react-dom | 18.3.1 | MIT |
| react-markdown | 10.1.0 | MIT |
| remark-breaks | 4.0.0 | MIT |
| remark-gfm | 4.0.1 | MIT |
| remark-parse | 11.0.0 | MIT |
| remark-rehype | 11.1.2 | MIT |
| remark-stringify | 11.0.0 | MIT |
| scheduler | 0.23.2 | MIT |
| source-map-js | 1.2.1 | BSD-3-Clause |
| space-separated-tokens | 2.0.2 | MIT |
| streamsearch | 1.1.0 | MIT |
| stringify-entities | 4.0.4 | MIT |
| style-to-js | 1.1.21 | MIT |
| style-to-object | 1.0.14 | MIT |
| styled-jsx | 5.1.1 | MIT |
| trim-lines | 3.0.1 | MIT |
| trough | 2.2.0 | MIT |
| tslib | 2.8.1 | 0BSD |
| unified | 11.0.5 | MIT |
| unist-util-is | 6.0.1 | MIT |
| unist-util-position | 5.0.0 | MIT |
| unist-util-stringify-position | 4.0.0 | MIT |
| unist-util-visit | 5.1.0 | MIT |
| unist-util-visit-parents | 6.0.2 | MIT |
| vfile | 6.0.3 | MIT |
| vfile-message | 4.0.3 | MIT |
| zwitch | 2.0.4 | MIT |
