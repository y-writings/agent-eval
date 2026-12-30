# agent-eval

Jev による Codex のレビュー指摘の分類を、後から人の判断と比較するための土台です。
現在はデータ契約と合成テストのみを提供します。分類や API 通信は行いません。
結果は助言に限り、GitHub へのコメント、承認、解決、マージは行いません。

## セットアップとオフライン検証

mise と Node.js（npm を含む）を用意し、設定を確認してから実行します。
初回のツールと依存関係の取得にはネットワークが必要です。

```sh
mise trust
mise install
mise run check
```

導入後、合成テストだけをオフラインで再実行できます。認証情報は不要です。

```sh
mise exec -- uv run --locked --offline python -I -m unittest discover -s tests
```

## JSONL 契約

UTF-8 で 1 行に 1 指摘を記録します。次は架空の例です。

<!-- markdownlint-disable MD013 -->

```jsonl
{
  "source_url": "https://github.com/example/synthetic/pull/1#discussion_r123",
  "review": {
    "review_head": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "finding": "Check bounds",
    "previous": [
      "Check index"
    ]
  },
  "actual": {
    "decision_head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "scope": "out",
    "duplicate": "yes",
    "fixed_after_change": "unknown"
  }
}
```

<!-- markdownlint-enable MD013 -->

- `source_url` は公開 GitHub PR のレビューコメントへの固定リンクです。
- 分類に使うのは `Example.review` だけです。対象コミットの SHA、当時の指摘本文、
  それより前の指摘を古い順に入れます。先行指摘がなければ空配列にします。
  後日の編集、返信、修正後の差分や正解は含めません。
- `actual` には判断時の SHA と実際の判断を記録します。対象範囲内か
  (`scope` は `in` / `out`)、先行指摘と重複するか (`duplicate` は `yes` / `no`)、
  変更後に修正されたか (`fixed_after_change` は `yes` / `no`) は独立です。
  不明な軸は `unknown` と明記し、否定と区別します。
- 関連する PR はスタック単位、それ以外は PR 単位でまとめて分割し、
  調整用と評価用に同じ指摘や関連する修正がまたがるのを防ぎます。

## データと認証情報

送信・コミットできるのは公開確認済みの情報と合成データだけです。
`agent_eval.contracts.parse_line` は、信頼できる検証関数 `verify_public` が
レコード全体に対して明示的に `True` を返す場合だけ受理します。
URL の形やデータ自身の申告は証明になりません。実データでは匿名で閲覧できる
出典と各項目を照合し、当時の内容と順序も確認してください。
未確認、非公開、検証失敗は拒否します。現在は実データ用の検証器を提供していません。
テストのモックは合成データ専用です。手元のデータや結果は Git 管理外に置きます。

将来の HTTP 通信には標準ライブラリを使い、呼び出し前に
`agent_eval.config.require_api_key()` で環境変数 `TYPESAFE_API_KEY` を確認します。
未設定や空の場合は停止します。キーとヘッダーは例外、ログ、保存データに含めません。
`.mise/config.local.toml.example` は空の設定例です。
