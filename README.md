# agent-eval

Codex の指摘を範囲・重複・修正の三軸で評価し、人の判断と比較します。
分類は候補です。GitHub へのコメント、承認、解決、マージは行いません。

## オフラインで試す

mise と Node.js（npm を含む）を用意します。初回の導入には通信が必要です。

```sh
mise trust
mise install
mise run check
```

以降の合成例ではキーも通信も不要です。dry-run は本文を表示せず、
モデル・ファイルの SHA-256・軸別の問い数・重複を除いた見積もりを返します。
mock は全確率を 0.9 と仮定して集計まで進めます。精度の測定には使えません。

```sh
evaluate() {
  mise exec -- uv run --locked --offline python -I -m agent_eval "$@"
}
evaluate dry-run tests/synthetic.jsonl
evaluate mock tests/synthetic.jsonl \
  --audited-sha256 \
  8b3c904fb038542afcf362ade2d5f12708824f119c253fca10c7952e81812f42
```

収集を含む通信の合成テストだけを再現する場合は次を使います。

```sh
mise exec -- uv run --locked --offline python -I -m unittest discover -s tests
```

## 公開データを用意する場合

実収集には別途許可と GitHub への接続が必要です。
まず匿名 REST の GET で、公開リポジトリと投稿元、URL、本文を確認します。
認証やリダイレクトは使いません。対象は Codex の行コメントです。
コメントまたはレビューが 100 件以上ある PR、編集済みの対象指摘は拒否します。

1. `evaluate collect "$url"` に GitHub の指摘リンク
   （末尾が `/pull/1#discussion_r123` の形式）を渡します。
   初回は内容のハッシュだけを返します。
2. 匿名で同じ PR とコミットを開き、対象・先行指摘、仕様と変更ファイルを
   確認します。公開されていても秘密、個人情報、生ログ、内部資料、正解が
   含まれる場合は除外します。機械的なパターン検査には限界があります。
3. 確認できた場合だけ、初回の値を指定して 1 行ずつ保存します。
   返却値がハッシュだけなら内容が変わったため再確認します。

```sh
umask 077
mkdir -p data outputs
evaluate collect "$url" --confirm-public "$snapshot" > data/item.jsonl
```

実データも結果も Git 管理外に置きます。追跡する JSONL は合成例だけです。

### 収集時のスレッド状態（任意）

通常は `resolution` の isResolved と isOutdated がともに unknown です。
将来、読み取りを許可された既存の GitHub トークンがある場合だけ、
環境変数 AGENT_EVAL_GITHUB_READ_TOKEN に設定し、上記の collect の
初回と確認時の両方に `--thread-state` を付けます。匿名確認が済んだ後、
[GitHub のスレッド情報](https://docs.github.com/en/graphql/reference/pulls)
を読み取り専用の GraphQL query で照合します。本文は取得しません。
リポジトリの公開状態と ID、PR の ID・番号・head、親コメントの ID と
URL、返信リンクを照合します。認証失敗、未設定、不一致、ページ不足、
応答の欠落時は両方 unknown です。匿名で確認できない指摘は収集しません。

これは収集時点の状態です。解決時点や理由、修正の有無は確定できません。
返信の申告や人の正解と分けて保存し、分類や集計には使いません。
live の公開再確認は匿名で行い、過去のスレッド状態は再取得しません。

## 証拠と正解

UTF-8 の JSONL で 1 行 1 指摘です。`tests/synthetic.jsonl` が例です。

- `review` は original_commit_id を review_head とし、指摘と、
  それより前に提出された同じ PR の公開レビューの親コメントを記録します。
  編集や同時刻で順序を確認できない先行候補は除き、履歴を不完全とします。
  削除された投稿は復元できません。履歴が疑わしい例は除外します。
- `evidence.spec` には review_head 直下の TASK.md を使います。
  当該タスクの仕様だと確認できる場合に限ります。`evidence.diff` は
  review_head から収集時の PR head（decision_head）へ前進した場合に、
  指摘ファイルを両 SHA で読み、差分を生成します。取得不能、変更なし、
  改名などで証拠が足りない場合はその軸を unknown とします。
- `replies` は対応を調べる公開リンクです。「修正しました」「修正不要」など
  定型の返信は申告として併記します。返信やスレッド状態は
  モデルに渡しません。resolved、outdated、マージから修正を推測しません。
- `actual` の初期値は全軸 unknown です。人が候補を見る前に公開仕様、
  先行指摘の原因と箇所、両 SHA の差分や再現テストを照合します。
  返信で修正不要とされても理由を独立に確認します。根拠のリンクと
  判定者を別途記録し、再確認できた軸だけ scope を in/out、
  duplicate と fixed_after_change を yes/no に編集します。
  元の指摘は重複先でも対応が必要な場合があります。
  不一致や根拠不足は unknown のままにします。
- 同じ PR や関連スタックはまとめて調整用と評価用に分けます。
  評価用を見て閾値を調整しません。監査後に dry-run で得たファイル全体の
  SHA-256 を指定します。ハッシュは確認後の変更を検知するためのものです。

## 結果の読み方

[公式の設計方針](https://typesafe.ai/blog/dont-call-it-a-decision-model)
に沿って、指摘に仕様、個々の先行指摘、差分のいずれかだけを添えます。
証拠が十分か、その軸の条件を満たすかを別々に問い、rows に確率と規則を残します。
十分性が 0.8 以上で yes が 0.8 以上なら肯定、0.2 以下なら否定です。
重複は同じ原因と箇所を問います。文面一致だけでは決めません。
一件でも肯定なら重複、完全な履歴で全件否定または先行なしなら非重複です。
残りは理由付きの unknown です。どの軸も他の軸を上書きしません。

metrics は各軸の総数、正解既知数、正解数、一致率、混同行列
（実際→候補、未出現はゼロ）、不一致と危険な見逃しの一覧・件数です。
一致率の分母は正解既知数で、候補の棄権も含み、分母ゼロなら null です。
範囲内を範囲外、非重複を重複、未修正を修正済みとする誤りを危険と数えます。

## 将来、実行が許可された場合だけ

現段階では実 API を実行しません。実行前に公式の利用規約、データ保持、
[料金](https://typesafe.ai/pricing)、[API 仕様](https://api.typesafe.ai/docs)、
[使い方](https://docs.typesafe.ai/) と支出許可を再確認します。
通常は承認後に環境変数 TYPESAFE_API_KEY でキーを渡します。
送信先は api.typesafe.ai の POST /v1/systemone、モデルは jev-1.16.0 固定です。

正確な tokenizer を使わず、各 JSON の UTF-8 バイト数の 2 倍に
512 を加えた余裕込みの推定です。期間割引を見込まず通常の入力 100 万
トークン当たり 0.042 米ドル、出力無料で計算します。金額の単位は
10 億分の 1 米ドルです。usage は実応答のトークン数、standard_nano_usd は
通常単価での換算額です。請求額とは異なる場合があります。

dry-run と人手確認を済ませ、提供元でも支出を制限してから
`evaluate live data/item.jsonl --audited-sha256 "$digest"` に
`--max-input-tokens` と `--max-nano-usd` の整数上限を両方指定します。
全件を匿名で再照合し、推定と累積使用量で送信を制限します。
単発の推定超過まで防ぐ保証はありません。重複は初回だけ計上し、
送信前に ~/.agent-eval/sent にリクエストのハッシュを記録します。
失敗時も自動再送しません。中断時は課金状況を提供元で確認してください。

### 所有者が 1Password の参照に切り替える場合

キー本体は非公開 Git にも保存しません。従来のローカル設定を残したまま、
所有者がリポジトリ外の `$HOME/.config/yororaji/infra-config-private` に
`agent-eval/config.toml` を用意します。次は架空の参照です。

```toml
[env]
TYPESAFE_API_KEY_REF = "op://example/service/key"
```

参照は保管庫・項目・任意のセクション・フィールドの順です。
各要素には英数字（ASCII）、ハイフン、下線を使います。
ファイルは TOML データとしてのみ読み、mise に登録しません。

所有者は参照先を確認し、まず `mise run check` と合成例の dry-run、
mock を実行します。これらは参照の解決も実際の認証確認も行いません。

`live` は上記のファイルを自動で探します。ファイルがある場合は
従来の環境変数に別のキーがあっても、参照だけを使います。
上記の実行許可と 1Password の読み取り許可を得た場合に限り、
`evaluate live` に `--resolve-key-ref` を追加します。
このフラグは参照の読み取りを許可するためのものです。
監査ハッシュと両上限の確認、公開証拠の再照合を終えてから
`op read` で一度だけ取得し、その実行中だけメモリで使います。

ファイルがあるのにフラグがない場合、設定が不正、読み取り不能、
設定ファイルがシンボリックリンク、または参照の解決に失敗した場合は停止します。
ファイルがなく、フラグもない場合だけ従来のキーを使います。
動作確認が終わるまで旧設定を保持します。戻すには所有者が
このリポジトリ用の `config.toml` だけを一時的に別の場所へ移し、
フラグを外します。送信履歴はそのまま残してください。
