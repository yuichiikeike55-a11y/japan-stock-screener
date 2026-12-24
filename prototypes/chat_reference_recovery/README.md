# ChatGPT側の欠損補助（非公開の参考評価）

本番ランキングを変更せず、同じ基準日で取得した実データを一時的に補い、既存v6の参考得点を再計算する。
Webページの価格・信用残・取得レスポンス・認証情報をGitHubへ書き込まない。
日次・週次信用残の自動取得や利用許諾を代行する機能ではない。

## 毎朝の順番

1. 検証済みの最新プライベート成果物 v6 とその source_ref・基準日を確認する。
2. 18 ETF の取得不足がある場合、ChatGPTで同一銘柄の日次時系列を個別に確認。
   XTKSの直近26営業日が全て揃うこと、日付・四本値・整数出来高・株式分割等の価格単位、
   当日終値を確認する。欠損日を推測しない。52週高値は同じ価格単位で確認できる場合のみ使用。
3. 既存 screener.py の build_sector_relative_ranks / score_sector_25 を呼ぶ。
   25MA方向・騰落率・出来高比・高値位置を既存採点にそのまま渡す。
4. 候補銘柄の信用残はChatGPTで日次を優先し、前営業日との連続性を確認する。
   日次が2営業日超古い/不明/混在ならこの補助では未評価（既存の許可済み週次入力は別経路）。
5. 地合いは既存6外部指標および検証済み国内9点の採点を使用。異なる終値・日時の値は採用しない。
6. 参考評価を既存v6の凍結済み主戦略・指値・上限点に合わせて再計算する。
   参考値は公式ランク・購入許可に転換しない。

## 接続方法
リポジトリルートで依存関係を用意し、Pythonから以下を呼び出す。
入力は許可された個人用途の一時メモリに限定し、GitHub Actionsのログ・成果物・公開JSONに残さない。

```python
from screener import build_sector_relative_ranks, score_sector_25
from prototypes.chat_reference_recovery.chat_recovery import (
    sessions_for, sector_reference, credit_reference, replay_reference,
)
sessions = sessions_for(base_date)
sector = sector_reference(sector_bundle, base_date, sessions,
                          build_sector_relative_ranks, score_sector_25)
credit = credit_reference(credit_rows, base_date, sessions)
result = replay_reference(snapshot, sector, credit, market_points,
                          base_date, verified_source_ref)
```

- sector_bundle: mode=chat_reference, base_date, sectors（18件）。
  各行に code/base_date/source/final_session_observed/same_price_share_basis/bars。
  barsは昇順の26日、各日 date/open/high/low/close/volume。
  オプション high52/high52_same_basis。
- credit_rows: code/current_date/previous_date/frequency=daily/unit=shares/
  same_balance_definition/buy_current/sell_current/buy_previous/sell_previous。
- market_points: 同じ基準日・正しい確定終値で既存 market_data.external_conditions.score_external を使い、
  検証済み国内地合い点を加えて10点へ換算した参考値。
- snapshot/source_ref: 検証済みの同一基準日 v6 非公開成果物。候補・既存価格を変更しない。

検証: `cd prototypes/chat_reference_recovery && python -m unittest -v`
実データはソース管理対象外。補助スクリプト単独では公式公開条件を解除できない。
正式データへの復旧には、長期保管・機械利用・二次利用許可の確認、全18セクター本番データ検証、
最新の正式公開フローの回帰テストが必要。

## 日々の自動切り替え（ChatGPTからの要求時）

1. 非公開データrepoの直近コミット（mainおよび recent commits）から workflow_dispatch / schedule の成功 run を確認する。
2. private-screening.yml を実行時の head SHA で読み、uses と source_ref が同一40桁SHAであることを確認。
   同じrunの成功job、verified-paper-evaluation成果物、未期限切れ、SHA256を照合。
   同日最新の optimizer_v6_latest.json を選ぶ。別日・将来生成・旧モデル・未検証データは不採用。
3. daily_recovery.verified_artifact と recovery_plan で不足箇所のみ取得する。
   セクター不足なら相対順位のため18 ETF、信用不足なら不足銘柄だけ、地合い不足なら6外部指標。
4. 取得できた補助入力のみdaily_recovery.apply_recoveryに渡す。
   既存得点を上書きしない。残った欠損はnull・評価済み配点を表示し、合計100点・ランクは未確定。
   取得に失敗した銘柄だけ部分評価に留め、他銘柄の確認済み評価は残す。
5. 参考スコアと凍結済み価格は別物。試験モデルの参考値からS/A/Bや実注文許可を作らない。
   元のskip、キャップ、未確認トレンド、ATR/RR不適合は解除しない。

追加コードはネット接続やActionsの常時実行ではなく、ChatGPT呼び出し時のルーティング・整合性検証。
実行履歴・成果物やソースへアクセスできなければ、最新の正式/暫定取得済みデータだけを表示して停止する。
