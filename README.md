# plakoro_battle_result

ポケモンプラコロの対戦結果を記録・集計・公開するためのWebアプリケーションです。
Discord上で報告された対戦結果をもとに、シーズン別のポケモン使用率・勝率・対戦相性・先攻後攻戦績・進化形態別戦績・プレイヤー別戦績を確認できます。

---

## 主な機能

- **対戦メッセージ・戦績の登録（管理画面）**：メッセージ本文の絵文字から対戦結果・開始時/終了時ポケモン・対戦枠（通常対戦／バトルチャレンジ）を自動仮入力して `/battle` 画面で一括登録（交流会＋バトチャレの混在メッセージや2戦のみのバトチャレにも対応）
- **進化ポケモン集計**：開始時ポケモン（たねポケモン基準の通常戦績）と終了時ポケモン（終了形態別勝率・使用割合・進化先分布）を分けて集計。直近試合やキャラ詳細ページは最終進化ポケモンに対応
- **シーズン別・全シーズン合算集計**：`season_1`〜`season_4` および `all` の切り替えに対応
- **2つの公開形態に対応**
  - **GitHub Pages 版（`docs/`）**：SQLite（`data/pokemon.db`）から静的JSONを生成して公開
  - **AWS 版（`web/` + `app/lambda_api/`）**：DynamoDB + Lambda (HTTP API v2) + CloudFront/S3 + Discord OAuth2 認証で動的配信

---

## システム構成

### GitHub Pages 版（静的配信）
```text
Discord ──▶ 管理画面 (app/insert_app.py) / Bot
               │
               ▼
         SQLite (data/pokemon.db)
               │
               ▼  python3 scripts/output_result.py
         docs/data/ (静的JSON) ──▶ GitHub Pages (docs/)
```

### AWS 版（動的配信・メンバー限定認証）
```text
管理画面 (app/insert_app.py, DynamoDBモード)
               │
               ▼
         DynamoDB (13テーブル)
               │
               ▼
         Lambda (app/lambda_api/handler.py) ◀── API Gateway (HTTP API v2)
               │                                      ▲
               └──────────────────────────────────────┤
                                                      │ /api/*
                                              CloudFront + S3 (web/)
```

---

## ディレクトリ構成

```text
plakoro_battle_result/
├── app/                              # アプリケーション本体（管理画面・Bot・集計・Lambda API）
│   ├── insert_app.py                 # ローカル管理画面（Flask: メッセージ/試合/プレイヤー登録・論理削除）
│   ├── battle_parser.py              # Discord絵文字メッセージの戦績パーサー・自動登録
│   ├── battle_matches.py             # バトルチャレンジ（BO3）のシリーズ集計・判定
│   ├── discord_bot.py                # Discord Bot（通常対戦の自動登録・バトチャレ保存）
│   ├── evolutions.py                 # 進化マスタ・たねポケモン判定・進化経路バリデーション
│   ├── aws_utils.py                  # boto3クライアント・カウンター採番・Query/Scanヘルパー
│   ├── dynamodb_schema.py            # DynamoDB 13テーブルのスキーマ定義
│   ├── dynamodb_serde.py             # DynamoDB属性シリアライズ／デシリアライズ
│   ├── repository/                   # DB抽象化層（管理画面からSQLite / DynamoDBを切り替え）
│   │   ├── base.py                   #   リポジトリ共通インターフェース
│   │   ├── sqlite_repo.py            #   SQLite実装
│   │   └── dynamodb_repo.py          #   DynamoDB実装（トランザクション・論理削除・監査ログ）
│   ├── aggregation/                  # 純Python集計エンジン（Lambda APIとテストで使用）
│   │   ├── cells.py                  #   シーズン別セル集計
│   │   ├── stats.py                  #   使用率・戦績・相性・進化統計（終了形態別・進化先分布）
│   │   ├── lists.py                  #   試合一覧・直近履歴・試合数推移
│   │   ├── character.py              #   キャラクター詳細集計（進化ポケモン対応）
│   │   └── player.py                 #   プレイヤー一覧・詳細集計
│   ├── lambda_api/                   # AWS Lambda HTTP API v2 バックエンド
│   │   ├── handler.py                #   ルーティング（/api/auth/*, /api/me/*, /api/overview 等）
│   │   ├── auth.py                   #   Discord OAuth2認証・サーバー所属確認・セッション管理
│   │   ├── cache.py                  #   Lambdaインメモリキャッシュ（GSI整合性チェック付き）
│   │   ├── crypto.py                 #   セッション内トークンのAES-256暗号化
│   │   └── errors.py                 #   統一エラー・JSON/リダイレクトレスポンス生成
│   └── templates/                    # 管理画面（insert_app.py）用HTMLテンプレート
│       ├── insert_index.html         #   管理トップ・直近50戦一覧
│       ├── message_form.html         #   Discordメッセージ登録フォーム
│       ├── battle_form.html          #   対戦結果登録フォーム（開始時/終了時ポケモン・通常/バトチャレ統合）
│       ├── battle_challenge_form.html#   旧BO3専用フォーム（互換用）
│       ├── player_form.html          #   プレイヤー登録・Discord ID紐づけ
│       ├── confirm_delete.html       #   試合・シリーズの削除確認画面
│       └── _connection_banner.html   #   接続先（SQLite / DynamoDB）表示バナー
│
├── data/
│   └── pokemon.db                    # SQLiteデータベース（正本・バックアップ含む）
│
├── scripts/                          # バッチ・移行・検証スクリプト
│   ├── output_result.py              # SQLite → docs/data/ 静的JSON出力（全シーズン・進化統計含む）
│   ├── migrate_evolutions.py         # 進化マスタ作成・終了時ポケモンIDカラム追加＆NULL補完
│   ├── migrate_battle_challenges.py  # BO3対応スキーマ移行（初回用）
│   ├── verify_aws_setup.py           # DynamoDB 13テーブル・GSI・TTL・PITRの構成検証
│   ├── migrate_to_dynamodb.py        # SQLite → DynamoDB 移行（--dry-run / --execute / --verify）
│   ├── check_integrity.py            # DynamoDB データの整合性チェック（進化経路チェック含む10項目）
│   ├── export_to_sqlite.py           # DynamoDB → SQLite + サイドカーJSON 逆エクスポート（ロールバック用）
│   └── build_test_fixtures.py        # 匿名化テストフィクスチャ＆ゴールデンJSON生成
│
├── docs/                             # GitHub Pages 公開用サイト（静的JSONを読み込み）
│   ├── index.html                    # トップ（総試合数・直近3戦・ランキング・先攻後攻・進化統計・対戦成績）
│   ├── recent_battles.html           # 直近30戦・バトルチャレンジ履歴
│   ├── input_form.html               # Discord投稿用の戦績入力補助ツール
│   ├── characters/character.html     # キャラクター別詳細（進化先分布・進化ポケモン詳細対応）
│   ├── players/                      # プレイヤー一覧（index.html）・詳細（player.html）
│   ├── assets/                       # CSS・JS・絵文字画像（emoji_images/）・タイプ画像（type_images/）
│   └── data/                         # 集計JSON（season_1〜4/, all/, emoji.json, players.json）
│
├── web/                              # AWS (S3 + CloudFront) 配信用フロントエンド（/api/* を呼び出し）
│   ├── index.html / recent_battles.html / input_form.html / mypage.html
│   ├── characters/character.html     # キャラクター詳細（API連携）
│   ├── players/                      # プレイヤー一覧・詳細（API連携）
│   ├── assets/                       # CSS・JS（api.js, common.js 等）・画像
│   └── data/emoji.json               # 絵文字定義
│
├── tests/                            # 自動テスト（unittest）
│   ├── test_battle_parser.py         # 絵文字パース・仮入力フォームのテスト
│   ├── test_battle_challenges.py     # バトルチャレンジ（BO3）のテスト
│   ├── test_evolutions.py            # 進化マスタ・バリデーション・進化集計・混在メッセージ・Lambda API結合テスト
│   ├── test_aggregation_golden.py    # 集計エンジンとゴールデンJSONの一致検証
│   ├── test_lambda_api.py            # Lambda API・OAuth認証・キャッシュ・権限のテスト
│   ├── test_repository_and_migration.py # リポジトリ契約・移行・逆エクスポートのテスト
│   ├── fake_dynamodb.py              # テスト用インメモリDynamoDBモック
│   └── fixtures/                     # 匿名化DB・ゴールデンJSON
│
├── plakoro_lambda.zip                # AWS Lambda デプロイ用パッケージ（arm64 / Python 3.12）
├── requirements.txt                  # 基本依存パッケージ
└── requirements-aws.txt              # AWS / Lambda / 管理画面用パッケージ（boto3, cryptography, flask）
```

---

## よく使うコマンド

### 日常運用（GitHub Pages 版）

```bash
# 1. 管理画面を起動（SQLiteモード）
python3 app/insert_app.py

# 2. GitHub Pages用JSONデータ生成（docs/data/ を更新）
python3 scripts/output_result.py

# 3. 全テスト実行
python3 -m unittest discover -s tests -v
```

### AWS（DynamoDB / Lambda / S3）移行・デプロイ時

```bash
# 事前検証（テーブル構成確認 & 移行ドライラン）
python3 scripts/verify_aws_setup.py --prefix plakoro_prod_ --profile plakoro-prod-migrator
python3 scripts/migrate_to_dynamodb.py --dry-run

# 本番データ移行 & 整合性チェック
python3 scripts/migrate_to_dynamodb.py --execute --prefix plakoro_prod_ --profile plakoro-prod-migrator
python3 scripts/check_integrity.py --prefix plakoro_prod_ --profile plakoro-prod-migrator

# Lambda 用 zip の再ビルド（app/ 更新時）
rm -rf /tmp/lambda_build plakoro_lambda.zip
mkdir -p /tmp/lambda_build
pip install --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 \
  --only-binary=:all: --target /tmp/lambda_build cryptography
cp -r app /tmp/lambda_build/app
(cd /tmp/lambda_build && zip -qr /tmp/plakoro_lambda.zip .) && mv /tmp/plakoro_lambda.zip ./plakoro_lambda.zip

# 管理画面を起動（DynamoDBモード）
PLAKORO_STORAGE_BACKEND=dynamodb PLAKORO_DYNAMODB_TABLE_PREFIX=plakoro_prod_ AWS_PROFILE=plakoro-prod-admin python3 app/insert_app.py
```

### DBスキーマ移行（初回・冪等）

```bash
python3 scripts/migrate_evolutions.py
```
