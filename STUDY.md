# Feature-only review study

This experiment asks whether a classifier can help a human reviewer when the
original reports are unavailable. It produces no filtering, approval, resolution
or write actions. Offline rehearsal uses no network. The live stage is limited
to the frozen synthetic feature-only protocol below.

## Reproduce the rehearsal

Use the repository's installed tools and locked dependencies.

```sh
study() {
  mise exec -- uv run --locked --offline python -I -m agent_eval.study "$@" tests/study.ndjson
}
study dry-run
study mock
```

The original `agent_eval` dry-run on `tests/synthetic.jsonl` estimates six
requests and 6,870 input tokens. Its constant mock predicts in, duplicate
and fixed, incorrectly excluding an active failure on the last axis.
The synthetic URL cannot supply a public snapshot for live verification.
The original route also uses raw finding, task, prior and change text.
Do not use that route for this study.

## Freeze the experiment

Each numbered line in `tests/study.ndjson` is one synthetic case. Lines 1–12
are for development. Freeze the rubric, thresholds, fixture hash, model and
baseline before scoring lines 13–72. The public holdout tests a fixed protocol,
with no claim of blinding or population representativeness. Do not tune on it.
A changed protocol needs fresh holdout cases.

The module owns the closed feature vocabulary and six fixed Noul questions.
The request builder only serializes the seven features into state. Labels,
line numbers and split membership stay local. Never add text, source, links,
logs, account details or real review data. No language field is needed.
Identical request bytes share one score within a split. Overlap across splits
fails validation.

### Adjudication before model access

The expected labels are synthetic stipulations for human review. Have a
reviewer check each axis independently before seeing scores. Record any
disagreement locally and freeze corrections before evaluation. Do not infer a
fix from agreement, merge or thread status.

- **Scope** asks whether the task covers the reported behavior. Explicit and
  excluded requirements give in and out. Missing or conflicting evidence gives
  unknown. A related requirement may be essential (in) or adjacent (out).
- **Duplicate** compares cause and site of the strongest prior report.
  Matching both supports yes even with incomplete history. No requires complete
  history and either no prior report or a definite mismatch. Otherwise abstain.
- **Fixed after change** requires an original reproduction. A continuing failure
  gives no. A passing reproduction on the changed path gives yes. Absent or
  conflicting tests leave the answer unknown. Partial results can reflect a
  surviving original failure or a different remaining failure.

The conservative baseline abstains on related requirements and partial results.
Cases 13 and 14 share identical features but differ on whether the requirement
is essential. Cases 15 and 16 differ on which failure remains. No deterministic
feature-only classifier can distinguish the members of either pair. Retain both
labels and show the cost of guessing.

### Read the report

For each axis require sufficiency of at least 0.8. A yes score of at least
0.8 is positive, at most 0.2 is negative, and the middle is unknown.
Missing or conflicting requirements and missing or conflicting reproduction
evidence force abstention. With no prior report, complete history yields no,
otherwise unknown. An incomplete history cannot establish a negative.

Confusion counts include unknowns. Agreement and per-label precision/recall
exclude unknown truth. Abstaining on known truth counts against recall.
Undefined rates are null. Coverage is the fraction of all cases answered.
Dangerous errors are false out, duplicate or fixed decisions. Inspect unknown
truth predictions separately. The active subset is in, nonduplicate and
unfixed. Count an active case only once even if two axes would exclude it.

The mock gives every question 0.9 and reports estimated input as simulated
usage. On the holdout it would exclude all eight active cases. The baseline
excludes zero. Model accuracy remains unknown. The last two columns count mock
abstentions and dangerous errors among all 60 cases.

| Axis               | Known | Base hits | Mock hits | Abstain | Danger |
| ------------------ | ----: | --------: | --------: | ------: | -----: |
| Scope              |    45 |        25 |        28 |      15 |      0 |
| Duplicate          |    45 |        45 |        21 |       5 |     24 |
| Fixed after change |    41 |        28 |        17 |      19 |     24 |

## Fixed live protocol

Fixture SHA-256:
`010ac22e0fd0405ef5e5e705e7d211ec84b2f27bf4dc610ee516a83b33b1f93b`.

Ordered distinct request bytes SHA-256 (joined by one newline):
`9e003678710c7e407953db32bc5678246b23e9eea7f6c5fcfe5e8b0042ec52db`.

The live command checks both hashes before selecting credentials. It sends only
the closed feature vocabulary and six named Noul questions over the existing
HTTPS transport. It makes 70 distinct requests and never retries; the ceiling
is 72 attempts and $0.20 for this study, not an ongoing allowance.

| Limit or estimate                        | Value        |
| ---------------------------------------- | -----------: |
| Input price per million tokens           |       $0.042 |
| Estimated input tokens                   |      221,558 |
| Estimated cost                           | $0.009305436 |
| Full-context reservation for 70 requests | $0.192675840 |
| Full-context reservation for 72 attempts | $0.198180864 |

Output tokens are free. On January 2, 2027, the [model documentation](https://docs.typesafe.ai/models)
listed a 64k per-request and 32k per-question default context for
`jev-1.16.0`; the conservative reservation is 65,536 input tokens per
request. The launch discount ended January 1 UTC. The default endpoint
`api.typesafe.ai` has the standard price, while the US-only endpoint costs
more. No special headers, aliases or retries are used. The
[System One API reference](https://docs.typesafe.ai/api/system-one) specifies
named answers and input/output token counts. Responses with invalid schema,
model, scores or usage stop the run.

### Check before execution on the operator's Mac

Review the [current price](https://typesafe.ai/pricing),
[model](https://docs.typesafe.ai/models), [API contract](https://docs.typesafe.ai/api/system-one),
[terms and retention](https://docs.typesafe.ai/legal) and
[account billing](https://console.typesafe.ai) immediately before execution.
If pricing, billing units, context or protocol differ, stop. Confirm prepaid
credits are sufficient without purchasing new credits, disable auto-recharge
if enabled, and check usage and account limits.
[Per-key spend limits are not available](https://help.typesafe.ai/articles/8310295754-who-can-create-and-manage-api-keys).
The local reservation is conditional on the documented provider limits; it is
not a server-side spending cap. Do not use any other key or endpoint for this
experiment. The study uses no actual review content.

With the standard 1Password reference configured, run once from the reviewed
checkout on the Mac:

```sh
mise run study:live
```

Executing this task confirms the provider checks above and explicitly permits
one reference lookup via `--resolve-key-ref`. The task uses
`$HOME/.config/yororaji/infra-config-private/agent-eval/config.toml` through
the existing loader. Invalid, unreadable or missing settings stop this task.
The lower-level live command supports the existing legacy environment key only
when the shared file is absent and no reference-resolution flag is supplied.
The key is not printed, stored in the result, or sent anywhere except the
configured API Authorization header.

The command reserves the full context for all distinct requests before reading
the key, checks another full-context reservation before each attempt, and
uses the existing exclusive body-hash ledger in `~/.agent-eval/sent`. If any
approved body has already been attempted, it stops before key lookup. A
failed or ambiguous attempt retains its marker; do not delete the ledger,
retry the command, or run it on a second machine. Reconcile actual usage
with the provider before authorizing any further study.

The task saves the successful evaluation JSON to the gitignored
`outputs/study-live.json` and writes `outputs/study-live-receipt.json` with
only the model, fixed hashes, request count, credential source, reference
SHA-256 and usage. The digest binds the successful lookup to the reference
without exposing it.
The receipt excludes scores, answers, key and reference. Existing files are
not replaced; a failed experiment does not publish either result. The evaluation
report includes the fixture and request hashes,
`credential_source` (only the source kind, not the reference or key),
token usage, estimated standard charge from actual input tokens, and
separate development and holdout reports. Keep the result locally.
Compare provider billing with the reported usage; the local conversion is not
the billing record.

Once the reference-based run succeeds and billing is reconciled, the obsolete
`TYPESAFE_API_KEY` assignment in `.mise/config.local.toml` can be removed
without removing other settings or the shared reference. The infrastructure
migration's `cleanup-legacy` deliberately leaves the existing agent-eval key
untouched pending this verification. A separate cleanup change can use the
receipt, all 70 attempt markers, the verified and saved standard reference,
and the operator's reconciliation of provider usage before removing only
that legacy assignment.\n\nThe read-only receipt checker is `mise run study:verify-receipt`. It verifies\nthe frozen request bytes, receipt counts and usage, current reference digest,\nand all attempt markers without reading the API key or contacting the provider.\nIt does not establish the provider's actual billing; reconcile that separately.\nDo not remove the send ledger.

Compare against human judgments and the baseline on the frozen holdout.
Stop further evaluation on any dangerous exclusion or absent improvement in useful
coverage without loss of agreement. Only if results warrant it, propose a separate
24-case synthetic routing study for ambiguous requests. That needs its own
approval. Keep authorization and credential decisions deterministic.
