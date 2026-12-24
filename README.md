# csv-doctor

**Diagnose a messy CSV, get a clean one back, and see exactly what changed.**

![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen) ![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

CSV exports often arrive with duplicate rows, three date formats in one column, prices stored as text, and `N/A` standing in for blanks. csv-doctor handles these in one command. It writes a cleaned UTF-8 CSV and a standalone HTML health report, and flags what it can't safely fix.

## Quick start

```bash
git clone https://github.com/AdilTajdar4/csv-doctor.git
cd csv-doctor
python csv_doctor.py file.csv
```

This writes `file.cleaned.csv` and `file.report.html` next to your input. The input file is never modified.

To get a `csv-doctor` command, install it from the cloned folder:

```bash
pip install .
csv-doctor file.csv
```

## Example

Input, `messy_customers.csv`:

```csv
Customer ID, Name ,Email,Signup Date,Amount,Amount,Active,Notes
1,  Ali   Khan ,ali@example.com,2024-01-05,"$1,200.50",1200.5,yes,ok
2,Sara Ahmed,sara@example.com,06/02/2024,€950,950,TRUE, N/A 
3,Usman  Raza,usman@example.com,Jan 7 2024,Rs 1,100.00,1100,no,
2,Sara Ahmed,sara@example.com,06/02/2024,€950,950,TRUE, N/A 
4,Ayesha Malik,ayesha@example.com,2024-02-11,"$98,000.00",98000,yes,<script>alert(1)</script>
5,Bilal, bilal@example.com ,15/03/2024,(250.00),-250,false,late
6,Hina Tariq,hina@example.com,2024-03-20,unknown,300,yes
7,Omar Sheikh,omar@example.com,21/03/2024,$410.25,410.25,no,-
8,Zara Iqbal,,2024-04-01,$380.00,380,yes,vip
```

Terminal output:

```text
messy_customers.csv  |  utf-8-sig  |  delimiter ','
9 rows · 8 columns · Health 80/100 · 16 issues · 1 duplicates · 5 missing · 1 ragged
Input data rows start at 1, excluding the header.
  Ragged rows (first ten) [7]
  Customer ID (integer)  0 missing (0.0%)  
  Name (text)  0 missing (0.0%)  
  Email (text)  1 missing (12.5%)  
  Signup Date (date)  0 missing (0.0%)  Mixed date formats
  Amount (float)  0 missing (0.0%)  Mixed types (1), rows 7 · Outliers (1), rows 5
  Amount_2 (float)  0 missing (0.0%)  Outliers (1), rows 5
  Active (boolean)  0 missing (0.0%)  
  Notes (text)  4 missing (50.0%)  
  Whitespace in header 2
  Duplicate header 6: Amount
  Renamed headers: 2
  Trimmed cells: 3
  Cleared missing tokens: 3
  Rejoined split numbers: 1
  Removed duplicates: 1
  Padded rows: 1
  Normalized numbers: 7
  Normalized dates: 4
Wrote messy_customers.cleaned.csv
Wrote messy_customers.report.html
```

Result, `messy_customers.cleaned.csv`:

```csv
Customer ID,Name,Email,Signup Date,Amount,Amount_2,Active,Notes
1,Ali Khan,ali@example.com,2024-01-05,1200.5,1200.5,yes,ok
2,Sara Ahmed,sara@example.com,2024-02-06,950,950,TRUE,
3,Usman Raza,usman@example.com,2024-01-07,1100,1100,no,
4,Ayesha Malik,ayesha@example.com,2024-02-11,98000,98000,yes,<script>alert(1)</script>
5,Bilal,bilal@example.com,2024-03-15,-250,-250,false,late
6,Hina Tariq,hina@example.com,2024-03-20,unknown,300,yes,
7,Omar Sheikh,omar@example.com,2024-03-21,410.25,410.25,no,
8,Zara Iqbal,,2024-04-01,380,380,yes,vip
```

Two details to notice:

- `06/02/2024` became 6 February because other dates in the column (`15/03/2024`, `21/03/2024`) can only be day-first.
- `Rs 1,100.00` had no quotes, so its comma split the row. csv-doctor rejoined it.

## Features

**Reading the file**
- Detects UTF-8, UTF-16 (with BOM), Windows-1252 and Latin-1, and handles byte order marks
- Detects comma, semicolon, tab and pipe delimiters

**Fixing structure**
- Trims headers, names empty ones and makes duplicates unique (`Amount`, `Amount_2`)
- Rejoins numbers split by unquoted thousands separators in comma-delimited files
- Pads short rows, trims long ones and reports both as ragged

**Cleaning values**
- Trims cells and collapses repeated spaces
- Blanks missing-value tokens: `NA`, `N/A`, `null`, `none`, `NaN`, `-`, `?` (any letter case)
- Optionally fills missing cells with the mean, median, mode, zero or a fixed value
- Removes duplicates after cleaning, so rows that differ only in spacing or missing tokens still match
- Normalizes currency (`$`, `€`, `£`, `Rs`), thousands separators, percentages and accounting negatives: `$1,200.50` → `1200.5`, `25%` → `0.25`, `(250.00)` → `-250`
- Converts recognized dates to ISO format, inferring day/month order per column

**Flagging problems**
- Infers each column's type: integer, float, boolean, date, datetime or text
- Flags mixed types, mixed date formats, ambiguous dates and IQR outliers without removing any values
- Scores the file's health from 0 to 100

## Options

| Option | Effect |
|---|---|
| `-o`, `--output PATH` | Cleaned CSV path (default `NAME.cleaned.csv`) |
| `--report PATH` | HTML report path (default `NAME.report.html`) |
| `--fill-missing STRATEGY` | `none` (default), `mean`, `median`, `mode`, `zero` or `value:X` |
| `--keep-whitespace` | Preserve whitespace in nonmissing text |
| `--keep-duplicates` | Keep duplicate rows; they are still counted |
| `--no-normalize-numbers` | Preserve number formatting, so `25%` stays `25%` |
| `--no-clean` | Skip writing the CSV |
| `--no-report` | Skip writing the HTML report |
| `--json` | Print JSON instead of the terminal summary |
| `--version` | Show the version |
| `-h`, `--help` | Show help |

`mean` and `median` fill numeric columns only. `zero` fills numeric columns and columns with no values at all.

```bash
# Diagnose only, write nothing
python csv_doctor.py file.csv --no-clean --no-report

# Fill numeric gaps with the median
python csv_doctor.py file.csv --fill-missing median

# Machine-readable output; add --no-clean --no-report to skip the files
python csv_doctor.py file.csv --json
```

The exit code is `0` on success and `1` if the file can't be processed.

## The HTML report

The report is a single file with no scripts or external assets, so you can open it offline or email it. It shows:

- Detected encoding, delimiter and output row count
- Summary cards: rows, columns, health score, issues found, duplicates removed, missing cells
- A table with each column's type, missing %, unique values, outliers and issues
- Header problems and ragged rows, with example row numbers
- Every type of cleaning action taken, with counts

Column statistics are calculated after duplicate handling and before filling. Row numbers refer to the original data, starting at 1 after the header.

## How it works

- **Dates:** if a column has dates that can only be day-first, or only month-first, that order is applied to its ambiguous dates. With no evidence, or conflicting evidence, ambiguous dates are flagged and left as they are.
- **Outliers:** numeric columns with at least four numbers are checked, and values more than 1.5 × IQR outside the quartiles are flagged.
- **Health score:** `100 × (1 − issues / ((rows + 1) × columns))`, rounded, with a minimum of 0. Use it to compare files, not as proof that the data is correct.

## Limitations

- **Leading zeros and `+` signs are dropped** from values that look numeric, so `00123` becomes `123`. Use `--no-normalize-numbers` for files with ZIP codes, phone numbers or padded IDs.
- Extra fields in long rows are discarded if they can't be rejoined as a number. Check the ragged rows in the report.
- Rejoining split numbers is a heuristic, so review the result if a row has several adjacent numeric columns.
- Currency symbols are removed, not converted. Avoid mixing currencies in one column.
- Decimal commas (`1.234,50`) and two-digit years are not recognized.
- The first row must be a header, and the whole file is loaded into memory.
- Existing output files at the same path are overwritten.

## Tests

```bash
pip install pytest && pytest -q
```

The suite has 33 tests. pytest is needed only for development; csv-doctor itself uses just the Python standard library.

## License

[MIT](LICENSE) © Adil Tajdar
