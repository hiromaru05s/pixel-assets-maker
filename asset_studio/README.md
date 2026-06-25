# Asset Studio

2Dゲーム用スプライトを、一貫したアートスタイルとキャラクター同一性を保ったまま、
装備・8方向・アニメーションを横断して量産するための **オーケストレーション層**。

設計の出発点は `../asset_generation_system_design.md`。本実装は、その設計の
弱点（=生成バックエンドの再現性・同一性ロックの具体化）を、**アダプタ抽象＋決定論的バックボーン**
で補完したものです。

## 設計上の判断（MDの「サブスク vs API」への回答）

MDでは「サブスクで叩く」か「API前提」かが未確定でした。本実装は両方を構造で吸収します。

- **生成器そのものは作らない。** その周り（規格・同一性・整形・命名・レビュー・エクスポート）を
  100%決定論的に作り、生成だけを差し替え可能な「アダプタ」にしました。
- 本番で使う生成バックエンドは2パターン:
  - **① `codex`（サブスク）** — `codex exec` を非対話で叩き、ChatGPTサブスクの課金枠で
    `gpt-image`（gpt-image-2）を生成。**API従量課金なし**。正典画像を `--image` で参照に渡して
    同一性を寄せる。Codex CLIが画像生成・編集に対応し「スプライトシート/プレースホルダアート」を
    公式に想定しているため成立する（要 `codex login`・有料プラン）。
  - **② `openai`（API）** — OpenAI画像API（`images.generate`/`images.edit`）を直接叩く。
    透過背景・サイズ指定・正典参照対応。**API従量課金**。要 `OPENAI_API_KEY`。
- 補助:
  - `manual` — 任意のツールへの手渡し（プロンプト＋参照を書き出し→生成→取込）。汎用フォールバック。
  - `mock` — **テスト専用**の決定論的ダミー。本番絵ではない。CI/配管検証用。

UIの生成バックエンドは「利用可能な先頭」を既定選択します（Codexがログイン済みなら①、
キーだけあれば②）。

## 補完したMDの弱点

| MDの未確定/弱点 | 本実装での補完 |
|---|---|
| 同一性ロックの実装手段が未定 | canonical画像から決定論的 `identity descriptor`(seed+主要色)を抽出し、全生成をその seedに条件づけ。知覚的判定は人間に残す（MDのQC方針に準拠） |
| 生成バックエンドの再現性 | アダプタ抽象。決定論adapterは入力同一→出力ピクセル一致を保証（テスト済み） |
| マニフェスト(JSON)の具体 | SQLiteの台帳＋ `/api/projects/{id}/manifest` でJSON出力 |
| 規格（アンカー/レイヤー/スロット/武器ポーズ）の具体 | `specs.py` に正規化座標の既定リグ・8方向レイヤー順序・スロット・武器カテゴリを実装 |
| エンジン出口の具体 | スプライトシート＋アトラスJSON＋**Godot 4 SpriteFrames(.tres)** を生成 |
| 人間レビューゲート | 各フレームに承認/却下/再生成。**承認済みのみエクスポート対象** |

## 起動

```bash
cd asset_studio
./run.sh                 # venv作成→依存導入→http://127.0.0.1:8000
```

手動で動かす場合:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.app:app --reload
```

ブラウザで <http://127.0.0.1:8000> を開く。

## 一貫性のための工夫（OpenAI公式 hatch-pet から移植）

単一スプライトの一貫性については OpenAI 公式の hatch-pet スキルが先行していたので、
その実践を取り込みました。

- **左右反転で半生成** — `S/SE/E/NE/N` の5方向だけ生成し、`W←E`・`SW←SE`・`NW←NE`
  を水平反転で導出（S/Nは対称）。生成数が8→5に。UIのトグルでオフ可（装備が左右非対称な時）。
  反転フレームも `adapter=mirror` として人間レビューを通る。
- **レイアウトガイド画像** — リグ座標から方向別ガイド（アンカー印・接地線・セーフ枠）を描き、
  生成器に第2参照として添付。「ガイド線は出力に含めるな」と明示。フレームサイズ・中央寄せ・
  接地・アンカー位置の一貫性が上がる。
- **クロマキー自動選定** — 本体パレットと最も離れたキー色（マゼンタ/シアン等）を自動選定して
  背景に使い、決定論的にノックアウト。「頬の色で顔が透明化」事故を防ぐ。
- **特徴記述＋プロンプト規律** — 正典の特徴記述を同梱し、最重要事項（=同一人物）を
  プロンプトの先頭と末尾の両方に置く。装飾エフェクト/余計な小道具/テキストを抑制。
- **コンタクトシート＋同一性ルーブリック** — 全フレームを1枚に並べて目視確認。
  8観点（種族/体型・顔・模様・パレット・装備意匠・装備左右・シルエット・輪郭）で
  1つでも崩れたら却下、という運用をUIに明示。

## 生成バックエンドの設定

### ① Codex サブスク（API課金なし）

```bash
npm install -g @openai/codex      # もしくは brew install codex
codex login                       # ChatGPTアカウントでログイン（有料プラン必須）
```

ログイン済みなら、サーバを起動して生成タブで `① Codex サブスク` を選ぶだけ。
細かい調整は環境変数で（任意）:

| 変数 | 既定 | 用途 |
|---|---|---|
| `CODEX_BIN` | `codex` | codexバイナリのパス |
| `CODEX_MODEL` | アカウント既定 | 推論モデル上書き（例 `gpt-5.4`） |
| `CODEX_TIMEOUT` | `240` | 1フレームの上限秒 |
| `CODEX_EXTRA_ARGS` | — | `codex exec` に追加で渡す引数 |

> 画像生成は included usage を通常の3〜5倍速く消費します（OpenAI公表）。枚数が多い日は②併用が無難。

### ② OpenAI 画像API（従量課金）

```bash
export OPENAI_API_KEY=sk-...
export OPENAI_IMAGE_MODEL=gpt-image-1   # 任意。gpt-image-2 にも切替可
export OPENAI_IMAGE_SIZE=1024x1024      # 任意
```

生成タブで `② OpenAI 画像API` を選ぶ。正典画像があれば `images.edit` で参照渡し、無ければ生成。

## 使い方（最小縦串）

1. **0. プロジェクト/規格** — プロジェクトを作成（既定規格が入る）。
2. **2.5 キャラ同一性** — キャラを追加。正面1枚をアップロードして同一性ロック（任意。無くても名前seedで動く）。
3. **装備スロット** — 武器など装備を登録（武器はカテゴリと紐づく）。
4. **生成 & レビュー** — バックエンド＝`mock`、武器カテゴリ・アニメ・装備を選び「8方向を生成」。
   各セルを承認/却下/再生成。`manual`を選ぶとhandoffパケットが出て、生成画像を各セルで取込。
5. **エクスポート** — キャラ＋装備セットを選び、`sheet.png`/`atlas.json`/`sprite_frames.tres` を出力。

## テスト

```bash
pip install pytest
pytest -q
```

再現性・同一性持続・レビューゲート・Godotエクスポート・handoffパケット書き出しに加え、
①Codexアダプタの配線（生成PNGの回収・整形）と②OpenAIアダプタのキー欠如時の安全停止を検証します。

## ディレクトリ

```
asset_studio/
  backend/
    app.py            FastAPI ルート + 静的配信
    db.py             SQLite マニフェスト（台帳）
    specs.py          規格（ステップ0〜3）— 純データ/純関数、再現性の核
    imaging.py        決定論的整形（透過/サイズ/量子化/identity抽出）
    pipeline.py       オーケストレーション（GenRequest組立・実行・履歴）
    export.py         スプライトシート + atlas.json + Godot .tres
    adapters/         生成アダプタ（base/codex_cli/openai_api/manual/mock）
  frontend/           ビルド不要の vanilla JS SPA
  tests/              pytest E2E
  data/               実行時生成（DB・アセット・エクスポート）
  run.sh
```

## Godotへの取り込み

`sprite_frames.tres` と `sheet.png` を同じフォルダに置き、`AnimatedSprite2D` の
`SpriteFrames` に割り当てると、`IDLE_S` / `WALK_E` のように
`{アニメ}_{方向}` 名のアニメーションが使えます。
