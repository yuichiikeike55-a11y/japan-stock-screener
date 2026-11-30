# japan-stock-screener
Free Japan stock 25MA pullback screener

## 朝の日経225現物指数

朝の正式評価では、株式評価基準日とその前の東証営業日の日経225現物指数の確定終値を比較します。月曜日や祝日明けも東証営業日を使います。朝7時の評価は前営業日の値動きを反映します。夕方は従来どおり地合いを省略します。

Yahoo Finance の `^N225` 日足を使う設定は、対象データの公開利用を許諾されている場合に限り、有効にできます。GitHub の **Settings → Secrets and variables → Actions → Variables** で `NIKKEI_YAHOO_PUBLICATION_ALLOWED` に `true` を設定します。許諾を確認できない場合は未設定のままにしてください。

公開利用が認められたデータを手動で使う場合は、同じ設定画面の **Secrets** でリポジトリシークレット `NIKKEI_CASH_JSON` を登録します。次は日付が11月27日の例です。実際の基準日と前営業日、終値、出所で更新してください。

```json
{
  "key": "nikkei225_cash_index",
  "symbol": "^N225",
  "source": "manual",
  "source_name": "",
  "base_date": "2026-11-27",
  "previous_date": "2026-11-26",
  "close_at": "2026-11-27T15:30:00+09:00",
  "previous_close_at": "2026-11-26T15:30:00+09:00",
  "close": null,
  "previous_close": null,
  "official_closes_verified": false,
  "derived_publication_allowed": false
}
```

終値はJSON数値で入力し、実際の出所を `source_name` に記載します。両方が確定終値と確認できた場合のみ `official_closes_verified` を、騰落率・採点結果を公開できる場合のみ `derived_publication_allowed` を `true` にします。手動入力も実行日ごとに基準日を照合します。生の終値は実行中だけ保持します。

承認前の検証は `fix/publication-quality` ブランチの **Daily Japan Stock Screener → Run workflow → morning** で実施できます。ローカルでは `BASE_DATE`、`CASH_MARKET_FILE`（一時出力パス）、`CASH_MARKET_RUN_ID`（実行ごとに異なる値）と入力を設定し、`python market_data_runner.py`、`python market_data_runner.py --validate`、`python screener.py` を順に実行します。検証用の作業ディレクトリから絶対パスでスクリプトを実行すると、ランキング出力も隔離できます。

## ランキングと個別指標の参照

正式・暫定のランキングから、基準日と公開状態を照合します。プラグインで `getStockMetrics` を使う場合はランキング行、個別レコード、`metrics` の銘柄コード・基準日を照合してください。暫定ランキングでは一致する行の `metrics` を優先できます。暫定個別 JSON を直接参照する場合のパスは `output/stocks_provisional/{code}.json` です。セクター情報も同じ基準日を要求します。18セクターの取得と検証に成功した場合は、暫定ランキングの公開時にも `getSectorIndicesLatest` が参照するセクター情報を同時に更新します。必要な指標が不足している場合は価格を算定不可とします。

最新の確定株式営業日に一致する正式ランキングを優先し、一致する正式がなければ同日の暫定を使います。両方の基準日が古い場合は最新ランキングを利用不可とし、過去の結果を表示する場合はその日付を明記します。`getScreeningHealth` の日付がランキングと異なる場合は、ヘルス情報を鮮度判定に使わないでください。
