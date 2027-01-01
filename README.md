# Payment Reconciliation Pipeline

A small nightly batch pipeline that reconciles synthetic payment processor records, internal ledger entries, and settlement records. It is designed to show the core data engineering work clearly: contracts, validation, deduplication, deterministic matching, exceptions, repeatable runs, and a daily report.

**All records are synthetic.** This project does not connect to a fintech company, process real payments, or use AI.

## Architecture

```mermaid
flowchart TD
    A["Nightly batch starts"] --> B["Generate synthetic input files"]
    B --> C["Processor payment CSV"]
    B --> D["Internal ledger CSV"]
    B --> E["Settlement CSV"]

    C --> F["Keep raw batch inputs"]
    D --> F
    E --> F

    F --> V{"CSV parses and headers are named, unique, and complete?"}
    V -- "No" --> T["Fail batch before writing outputs"]
    V -- "Yes" --> G{"Row values valid?"}
    G -- "Invalid row" --> Q["Quarantine row with reason"]
    G -- "Valid" --> H["Normalize fields and remove duplicate rows"]
    H --> I{"Accepted processor payment for this payment_id?"}
    I -- "Yes" --> J{"Amounts, currencies, dates, and fee math agree?"}
    I -- "No" --> O["Flag each orphan source record"]
    J -- "Yes" --> K["Write matched.csv"]
    J -- "No" --> P["Flag one exception per payment ID"]
    O --> X["Write exceptions.csv"]
    P --> X

    K --> R["Write daily report.json"]
    X --> R
    Q --> R
    R --> S["GitHub Actions saves an output artifact"]
```

## What the batch does

1. Creates three repeatable CSV inputs for a batch date.
2. Decodes each input as UTF-8, parses it in strict CSV mode, and checks its headers. A decoding error, parse error, missing required header, blank column name, or repeated column name stops the batch before it writes reconciliation outputs. Rows that parse but fail value validation go to quarantine.
3. Trims whitespace, uppercases currency codes, and removes identical normalized rows within each source.
4. Matches records by `payment_id` and checks payment and ledger amounts, currency agreement, settlement date, and `gross_minor - fee_minor = net_minor`.
5. Flags each accepted ledger or settlement record whose `payment_id` has no accepted processor payment in the batch.
6. Writes matched records, exceptions, quarantined rows, and a JSON quality report.

The synthetic inputs include clean matches, a missing ledger entry, a missing settlement, settlement gross and currency mismatches, inconsistent fee arithmetic, a late settlement, an exact redelivery, a malformed payment row, and one orphan record from each of the ledger and settlement sources.

Matching is deterministic. Missing, ambiguous, late-dated, and mismatched records receive named exception reasons for review. The pipeline does not guess a match. When multiple payment records remain for the same ID after deduplication, the pipeline records `multiple_payment_records` and skips comparisons that require a single payment. Checks on the ledger and settlement records themselves still run.

## Data contracts

| Input | Record grain | Required fields |
| --- | --- | --- |
| `payments.csv` | One processor payment | `payment_id`, `event_date`, `amount_minor`, `currency` |
| `ledger.csv` | One ledger entry | `ledger_entry_id`, `payment_id`, `posting_date`, `amount_minor`, `currency` |
| `settlements.csv` | One settlement record | `settlement_id`, `payment_id`, `settlement_date`, `gross_minor`, `fee_minor`, `net_minor`, `currency` |

`payment_id` is the shared matching key. Amount fields use non-negative integer minor units and must contain only ASCII digits (`0`–`9`) after whitespace is trimmed. Leading zeros are allowed. A nonempty amount with invalid syntax, such as `+100`, `1_000`, or `1.00`, sends the row to quarantine with `invalid_<field>`. The generator uses USD and EUR, which both have two decimal places. After whitespace is trimmed, source dates must be valid calendar dates in `YYYY-MM-DD` form. Other formats, including `YYYYMMDD` and ISO week dates, send the row to quarantine with `invalid_<field>`. Each file must use UTF-8 and may start with a UTF-8 byte order mark (BOM). The reader skips that marker before parsing the header in strict CSV mode. A decoding or parser error fails the batch and names the input file. Column names must be nonblank and unique, including any extra columns. Empty names and names containing only whitespace fail the batch. Rows with fewer cells than the header go to quarantine with `fewer_values_than_headers`. Include a cell for every named column, even when an extra column is blank. Values in extra named columns are ignored during reconciliation.

An orphan is a validated, deduplicated ledger or settlement row whose `payment_id` is absent from the validated payments for that batch. Its source record ID comes from `ledger_entry_id` or `settlement_id`. Source line numbers in `exceptions.csv` and `quarantine.csv` point to the physical line where the source CSV record ends. Blank lines count toward these numbers. For accepted records, the locations come from the rows retained after deduplication. Orphan and quarantine rows use the `source_row` column.

## Outputs

Each run writes under `data/output/<batch-date>/`:

- `matched.csv` — payments that passed every matching rule.
- `exceptions.csv` — `exception_grain=payment` gives one row per payment ID with reconciliation reasons and its payment amount and currency. These two fields are blank when multiple payment records remain for the ID. `exception_grain=source_record` gives one row per orphan with reason `orphan_source_record`, `source`, `source_record_id`, `source_row`, and `source_currency`. Ledger orphans fill `source_amount_minor`. Settlement orphans fill `source_gross_minor`, `source_fee_minor`, and `source_net_minor`. `event_date`, `posting_date`, and `settlement_date` show the validated dates available for review. A payment exception shows a date for each source with exactly one accepted record for that ID. An orphan shows only its own posting or settlement date. For payment exceptions, a single accepted ledger entry supplies `ledger_amount_minor` and `ledger_currency`. A single accepted settlement supplies `settlement_gross_minor`, `settlement_fee_minor`, `settlement_net_minor`, and `settlement_currency`. These columns are blank for an absent or ambiguous source and for orphan rows, which use the `source_*` fields.

  For payment exceptions, `payment_source_row`, `ledger_source_row`, and `settlement_source_row` show the input line for each source with exactly one accepted record for the payment ID. Each field is blank when its source is missing or has multiple accepted records. Orphan rows use `source_row`.

  For payment exceptions, `payment_record_count`, `ledger_entry_count`, and `settlement_record_count` show how many records each source has for the payment ID after validation and deduplication. A missing source has count `0`. Orphan rows leave all three counts blank.
- `quarantine.csv` — invalid source rows and their validation reasons. `source_record_id` shows the trimmed `payment_id`, `ledger_entry_id`, or `settlement_id` from the rejected row, depending on its source. The field is blank when the source record ID is missing.
- `report.json` — source counts, duplicates removed, match counts, exception and quarantine counts by reason, and matched and unmatched payment totals by currency. `exception_count` includes both `payment_exception_count` and `orphan_source_exception_count`. `orphan_source_totals_by_source_and_currency` groups ledger `amount_minor` and settlement `gross_minor`, `fee_minor`, and `net_minor` by source and currency. Unmatched payment totals include payment-grain exceptions with a single accepted payment. Ambiguous payment IDs still count toward `payment_exception_count`.

Generated inputs are kept under `data/raw/<batch-date>/`. Both data directories are ignored by Git. Running the same batch date regenerates the same synthetic rows and replaces that date's local files; it does not append duplicate output.

## Run locally

Requires Python 3.12 or newer. The pipeline uses only the Python standard library; no package installation is needed.

```bash
python -m payment_reconciliation --batch-date 2026-11-23
```

Pass a valid calendar date in `YYYY-MM-DD` format. The command rejects compact dates such as `20261123` and ISO week dates before writing any batch files. The latest supported demo date is `9999-12-30` because the generator needs the following day for its late-settlement example. The synthetic generator rejects `9999-12-31` before writing any batch files. Generated payment IDs use an eight-digit `YYYYMMDD` date segment on every platform, including years before 1000.

Omit `--batch-date` to use the computer's local date:

```bash
python -m payment_reconciliation
```

The command prints a short summary. Open the CSV files and `report.json` in the matching `data/output/<batch-date>/` folder to inspect the results.

To reconcile existing synthetic CSVs, place all three files under `data/raw/<batch-date>/` (or generate them with a normal run) and use:

```bash
python -m payment_reconciliation --batch-date 2026-11-23 --reconcile-only
```

This mode leaves the input CSVs untouched and writes the same outputs to `data/output/<batch-date>/`. If a required file is missing or unreadable, the batch fails before writing reconciliation outputs. Use `--data-dir` to point both paths at a different root.

## Nightly automation

`.github/workflows/nightly-reconciliation.yml` runs the synthetic batch daily at midnight in the Philippines (16:00 UTC) and can also be started manually from the Actions tab. GitHub scheduled runs use UTC and may be delayed during busy periods, so this is a portfolio demonstration rather than a guaranteed production schedule. The workflow uploads the report files as an artifact for seven days; it does not commit generated data to the repository.

## Repository structure

```text
.
├── .github/
│   └── workflows/
│       └── nightly-reconciliation.yml
├── payment_reconciliation/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── generator.py
│   └── pipeline.py
├── .gitignore
└── README.md
```

## Scope and limitations

- Every row is synthetic; generated exception rates do not describe real fintech operations.
- The demo models successful payment captures only and matches on an exact shared `payment_id`.
- No FX conversion, provider API, warehouse, dashboard, or cross-day lookback for late arrivals is implemented. When a payment ID has exactly one accepted payment, an event date after the batch date is flagged with `payment_after_batch_date`. A payment on the batch date passes this rule. A settlement dated after the current batch date is flagged for review. When a payment ID has exactly one accepted ledger entry, a posting date after the batch date is flagged with `ledger_after_batch_date`. A ledger entry posted on the batch date passes this date rule. When a payment ID has exactly one accepted payment and one accepted ledger entry, a posting date before the payment's event date is flagged with `ledger_before_payment_date`. A ledger entry posted on the payment's event date passes this date rule. When a payment ID has exactly one accepted payment and one accepted settlement, a settlement dated before the payment's event date is flagged with `settlement_before_payment_date`. A same-day settlement passes this date rule.
- Fee validation checks the arithmetic relationship between gross, fee, and net. There is no provider-specific fee schedule to compare against.
- The exception CSV is a review queue, not a user interface or an automated approval process.
- The scheduled workflow has no alerting or production SLA. Automated tests are a later milestone; the first version demonstrates the runnable data flow and row-level checks.

AI is intentionally out of scope. The matching rules are visible and explainable, which is the right baseline before considering any model-assisted exception triage.

## README references

These public data engineering project READMEs informed the organization of this document. Their wording and implementation were not copied:

- [AWS Ecommerce Data Platform](https://github.com/5H13LD2/aws-rds-pipeline)
- [Financial transaction data pipeline](https://github.com/Adetlo/txn-data-pipeline)
- [Data quality reconciliation framework](https://github.com/KiranReddy-data/data-quality-reconciliation-framework)

