# japan-stock-screener
Free Japan stock 25MA pullback screener

## 朝の大阪先物入力

朝の正式評価には、大阪取引所の日経225先物ラージの同一限月の日中終値と夜間終値が必要です。日経・JPXからの自動取得と公開利用条件を確認できるまでは、利用条件を確認したデータを手動で入力します。

GitHub の **Settings → Secrets and variables → Actions** で、リポジトリシークレット `OSAKA_FUTURES_JSON` に以下の項目を持つ JSON を設定します。スマートフォンで設定する場合も、価格は Workflow の公開入力欄ではなくシークレットに入力してください。設定後、**Actions → Daily Japan Stock Screener → Run workflow** で `morning` を指定できます。定期実行も同じシークレットを読みます。

- `product` は `OSE_NIKKEI_225_FUTURES_LARGE`、`comparison_basis` は `night_close_vs_day_close`。
- `source` は出所に応じて `nikkei`、`jpx`、その他の許諾済み確認値は `manual`。
- `evaluation_base_date` は株式評価基準日、`trading_date` は大阪先物の取引日。それぞれ `YYYY-MM-DD`。金曜夜間では通常、後者は翌月曜です。
- `contract_month` と `day_contract_month` は夜間・日中の限月をそれぞれ `YYYY-MM` で指定します。
- `day_quote_datetime` と `quote_datetime` は日中15:45・翌朝06:00の各終値日時を、オフセット付き ISO 8601 形式で指定します。
- `previous_close` は日中終値、`value` は夜間終値を JSON 数値で指定します。
- 両価格が終値と確認済みなら `official_closes_verified`、大阪先物の取引日とセッションを確認済みなら `ose_trading_date_verified`、公開ランキングへの騰落率・採点結果の掲載が許されるなら `derived_publication_allowed` を、それぞれ JSON の `true` にします。未解決の確認事項がなければ `manual_review_required` を `false` にします。

株式の直近確定営業日と照合し、通常の翌営業日または金曜から月曜の朝枠だけを正式評価対象とします。祝日・連休・年末年始などで比較セッションを確定できない場合や、シークレットが古い場合は地合いを除外します。終値の入力は毎回更新が必要です。生価格を含む検証用 JSON は GitHub Actions の一時ディレクトリに置き、公開ランキングやコミットには含めません。

ローカルでは `BASE_DATE`、`OSAKA_FUTURES_FILE`（入力 JSON のパス）、`OSAKA_MARKET_FILE`（一時出力パス）、`OSAKA_MARKET_RUN_ID`（実行ごとに異なる識別子）を設定し、`python market_data_runner.py`、`python market_data_runner.py --validate`、`python screener.py` を同じ設定で順に実行します。出力を別ディレクトリに隔離するには、そのディレクトリを作業ディレクトリにしてスクリプトを絶対パスで実行します。

## ランキングと個別指標の参照

正式・暫定のランキングから、基準日と公開状態を照合します。プラグインで `getStockMetrics` を使う場合はランキング行、個別レコード、`metrics` の銘柄コード・基準日を照合してください。暫定ランキングでは一致する行の `metrics` を優先できます。暫定個別 JSON を直接参照する場合のパスは `output/stocks_provisional/{code}.json` です。セクター情報も同じ基準日を要求し、必要な指標が不足している場合は価格を算定不可とします。

最新の確定株式営業日に一致する正式ランキングを優先し、一致する正式がなければ同日の暫定を使います。両方の基準日が古い場合は最新ランキングを利用不可とし、過去の結果を表示する場合はその日付を明記します。`getScreeningHealth` の日付がランキングと異なる場合は、ヘルス情報を鮮度判定に使わないでください。
