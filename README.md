# japan-stock-screener
Free Japan stock 25MA pullback screener

## 朝の外部地合い

朝7時（日本時間）は、日経225夜間先物の確定終値と直近の日経225現物確定終値の乖離率、S&P500・NASDAQ総合・NYダウ・SOXの確定終値の騰落率、VIX確定水準を使用します。重みは順に40・20・15・10・10・5%です。外部判定は `market_evaluation.external_market_condition`、内部地合いを含む判定は `market_evaluation.market_condition` を参照します。必須データが欠ける場合は正式採点を停止します。夕方は従来どおり地合いを省略します。

Yahoo Finance の取得は、対象データの価格と派生値を公開ランキングに掲載する許諾を確認できた場合に限り、非公開データリポジトリのActions変数 `EXTERNAL_YAHOO_PUBLICATION_ALLOWED` を `true` にして有効化します。自動化した夜間先物の取得元は未確定です。公開利用が認められた夜間終値を入手できた場合は、非公開データリポジトリのActionsシークレット `NIKKEI_OVERNIGHT_JSON` を使用します。

```json
{
  "base_date": "2026-11-30",
  "trading_date": "2026-12-01",
  "product": "OSE_NIKKEI_225_FUTURES_LARGE",
  "source": "manual",
  "source_name": "",
  "contract_id": "",
  "contract_id_verified": false,
  "close": null,
  "close_at": "2026-12-01T06:00:00+09:00",
  "official_close_verified": false,
  "publication_allowed": false
}
```

`source_name` は実際の取得元を、`contract_id` は確認できた限月（例 `2026-12`）または出所が明示する期近契約の識別子を入れます。出所で対象・終値・契約を確認し、価格と派生値を公開できる場合に該当フラグを `true` にします。現物終値は許諾済みのYahoo Financeから取得できます。手動で指定する場合は、`comparison_close`、`comparison_symbol: "^N225"`、`comparison_source: "manual"`、`comparison_date`（株式評価基準日）、`comparison_close_at`（現物取引の引け日時）を追加し、公開許諾と終値確認を両方の価格について行います。比較式は「夜間先物終値 ÷ 現物指数終値 − 1」です。出所が表示する先物前日比は採点に使いません。

## 非公開リポジトリでの実行

[呼び出し用Workflow](docs/private-screening-workflow.yml)を、`yuichiikeike55-a11y/japan-stock-screener-data` の `.github/workflows/private-screening.yml` に置きます。本番で使うときは、`uses` と `source_ref` を同じ承認済みコミットSHAに固定します。公開リポジトリはコードを提供し、スクリーニングの処理、ログ、アーティファクト、生成JSONは指定した非公開リポジトリ内に置きます。非公開側への保存には、そのリポジトリのActionsが発行する `GITHUB_TOKEN` を使用します。

初回は非公開リポジトリの **Actions → Private Japan Stock Screener → Run workflow** から `publish` をオフのまま実行します。市場データの自動取得・保存条件と検証結果を確認してから公開設定を行います。定期実行を有効にする設定は、非公開リポジトリのActions変数 `PRIVATE_SCREENING_SCHEDULE_ENABLED=true` です。

ローカルでは `BASE_DATE`、`EXTERNAL_MARKET_FILE`、実行ごとに異なる `EXTERNAL_MARKET_RUN_ID` と上記入力を設定し、`python market_data_runner.py`、`python market_data_runner.py --validate`、`python screener.py` の順に実行します。

## ランキングと個別指標の参照

非公開リポジトリを読むための [Actions API 定義](docs/private-screening-openapi.yml) を用意しています。GitHubのFine-grained tokenは、データリポジトリの **Contents: Read-only** のみに絞り、プラグインの認証を **API Key → Bearer** にします。

1. `getPrivateScreeningRevision` で取得したコミットSHAを、以降すべての `ref` に使います。
2. `getPrivateScreeningRanking` で正式・暫定の小さいランキングを読み、GitHub Contents APIの `content` をBase64からUTF-8のJSONに復号します。欠損や復号失敗時は取得不可と表示します。
3. 必要な銘柄だけ `getPrivateStockMetrics` で取得し、正式なら `stocks`、暫定なら `stocks_provisional` を指定します。ランキングの基準日・銘柄コード・公開区分を照合します。セクターも同じコミットと基準日のデータだけを使います。

正式・暫定のランキングから、基準日と公開状態を照合します。プラグインで `getStockMetrics` を使う場合はランキング行、個別レコード、`metrics` の銘柄コード・基準日を照合してください。暫定ランキングでは一致する行の `metrics` を優先できます。暫定個別 JSON を直接参照する場合のパスは `output/stocks_provisional/{code}.json` です。セクター情報も同じ基準日を要求します。18セクターの取得と検証に成功した場合は、暫定ランキングの公開時にも `getSectorIndicesLatest` が参照するセクター情報を同時に更新します。必要な指標が不足している場合は価格を算定不可とします。

最新の確定株式営業日に一致する正式ランキングを優先し、一致する正式がなければ同日の暫定を使います。両方の基準日が古い場合は最新ランキングを利用不可とし、過去の結果を表示する場合はその日付を明記します。`getScreeningHealth` の日付がランキングと異なる場合は、ヘルス情報を鮮度判定に使わないでください。
