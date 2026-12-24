"""CSV diagnosis and cleaning. Input data rows start at 1, excluding the header."""
import argparse
import codecs
import csv
import io
import json
import re
import statistics
import sys
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from html import escape
from itertools import islice
from pathlib import Path

__version__ = "0.1.0"
MISSING = {"", "na", "n/a", "null", "none", "nan", "-", "?"}
NUMERIC = {"integer", "float"}
NUMBER = re.compile(
    r"([+-]?)\s*(?:[$€£]|Rs\.?)?\s*([+-]?)"
    r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)"
    r"([eE][+-]?[0-9]{1,3})?\s*(%?)", re.I
)


def decode(data):
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for bom, encoding in [(codecs.BOM_UTF16_LE, "utf-16-le"),
                          (codecs.BOM_UTF16_BE, "utf-16-be")]:
        if data.startswith(bom):
            return data[2:].decode(encoding), encoding
    for encoding in ("utf-8", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1"), "latin-1"


def delimiter(sample):
    # Compare logical record widths so quoted punctuation doesn't win.
    candidates = {}
    for sep in ",;\t|":
        reader = csv.reader(io.StringIO(sample, newline=""), delimiter=sep)
        width = len(next(reader, []))
        if width > 1:
            matches = sum(len(r) == width for r in islice(reader, 30))
            candidates[sep] = (matches, width)
    if candidates:
        return max(candidates, key=candidates.get)
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def fix_headers(raw):
    names, issues, suffix = [], [], {}
    used = set()
    for i, original in enumerate(raw, 1):
        name = original.strip()
        if name != original:
            issues.append(f"Whitespace in header {i}")
        if not name:
            issues.append(f"Empty header {i}")
            name = f"column_{i}"
        base = name
        if name in used:
            issues.append(f"Duplicate header {i}: {name}")
            while name in used:
                suffix[base] = suffix.get(base, 1) + 1
                name = f"{base}_{suffix[base]}"
        used.add(name)
        names.append(name)
    return names, issues


def plain(n):
    value = format(n, "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def number(s):
    negative = s.startswith("(") and s.endswith(")")
    match = NUMBER.fullmatch(s[1:-1].strip() if negative else s)
    if not match:
        return None
    first, second, digits, exponent, percent = match.groups()
    if (first and second) or (negative and (first or second)):
        return None
    sign = "-" if negative else first or second
    power = (int(exponent[1:]) if exponent else 0) - (2 if percent else 0)
    return Decimal(sign + digits.replace(",", "") + "e" + str(power))


def parse_date(s, order=None):
    if re.match(r"^\d{4}-\d\d-\d\d[T ]", s):
        try:
            return "datetime", datetime.fromisoformat(re.sub("Z$", "+00:00", s)).isoformat(), "ISO datetime"
        except ValueError:
            return None
    match = re.fullmatch(r"(\d{1,4})([-/.])(\d{1,2})\2(\d{1,4})", s)
    if match:
        a, sep, b, c = match.groups()
        x, y, z = int(a), int(b), int(c)
        try:
            if len(a) == 4:
                return "date", date(x, y, z).isoformat(), sep.join("YMD")
            if len(c) != 4:
                return None
            if 1 <= x <= 12 and 1 <= y <= 12 and x != y and z:
                if not order:
                    return "date", s, "ambiguous"
            if x == y and not order:
                return "date", date(z, x, y).isoformat(), "symmetric"
            if x > 12 or (y <= 12 and order == "DMY"):
                return "date", date(z, y, x).isoformat(), sep.join("DMY")
            return "date", date(z, x, y).isoformat(), sep.join("MDY")
        except ValueError:
            return None
    if re.fullmatch(r"(?:[A-Za-z]+ \d{1,2},?|[0-9]{1,2} [A-Za-z]+) \d{4}", s):
        for fmt in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
            try:
                return "date", datetime.strptime(s.replace(",", ""), fmt).date().isoformat(), fmt
            except ValueError:
                continue
    return None


@lru_cache(maxsize=4096)
def classify(s):
    if s.lower() in {"true", "false", "yes", "no", "y", "n", "t", "f"}:
        return "boolean", s, None
    n = number(s)
    if n is not None:
        kind = "float" if "." in s.replace("Rs.", "") or "%" in s or n != int(n) else "integer"
        return kind, n, None
    return parse_date(s) or ("text", s, None)


def outliers(numbers):
    if len(numbers) < 4:
        return []
    q1, _, q3 = statistics.quantiles(numbers.values(), method="inclusive")
    margin = (q3 - q1) * Decimal("1.5")
    low, high = q1 - margin, q3 + margin
    return [i for i, n in numbers.items() if not low <= n <= high]


def analyze_column(name, j, rows, fill, normalize, actions):
    values = {i: row[j] for i, row in rows if row[j]}
    parsed = {i: classify(s.strip()) for i, s in values.items()}
    # Only valid, unequal year-last numeric dates establish an order.
    orders = {fmt[::2] for _, _, fmt in parsed.values()
              if fmt and fmt.startswith(("D", "M"))}
    if len(orders) == 1:
        order = orders.pop()
        for i, (_, _, fmt) in parsed.items():
            if fmt in ("ambiguous", "symmetric"):
                parsed[i] = parse_date(values[i].strip(), order)
    types = {t for t, _, _ in parsed.values()}
    numeric = "float" if "float" in types else "integer"
    temporal = "datetime" if "datetime" in types else "date"
    groups = {i: numeric if t in NUMERIC else temporal if fmt else t
              for i, (t, _, fmt) in parsed.items()}
    counts = Counter(groups.values())
    kind = max(counts, key=lambda t: (counts[t], t != "text"), default="text")
    mixed = [i for i, t in groups.items() if t != kind]
    formats = {fmt for _, _, fmt in parsed.values() if fmt and fmt not in ("ambiguous", "symmetric")}
    ambiguous = [i for i, (_, _, fmt) in parsed.items() if fmt == "ambiguous"]
    nums = {i: n for i, (t, n, _) in parsed.items() if t in NUMERIC}
    unusual = outliers(nums) if kind in NUMERIC else []
    issues = []
    for label, ids in [("Mixed types", mixed), ("Ambiguous dates kept", ambiguous),
                       ("Outliers", unusual)]:
        if ids:
            issues.append(f"{label} ({len(ids)}), rows {', '.join(map(str, ids[:10]))}")
    if len(formats) > 1:
        issues.append("Mixed date formats")
    missing = len(rows) - len(values)
    replacement = ""
    if missing:
        if fill == "zero" and (kind in NUMERIC or not values):
            replacement = "0"
        elif fill.startswith("value:"):
            replacement = fill[6:]
        elif fill == "mode" and values:
            replacement = Counter(values.values()).most_common(1)[0][0]
            mode_parsed = parsed[next(k for k, v in values.items() if v == replacement)]
        elif fill in ("mean", "median") and kind in NUMERIC:
            replacement = plain(getattr(statistics, fill)(nums.values()))
    for i, row in rows:
        if i not in parsed:
            row[j] = replacement
            actions["Filled missing cells"] += bool(replacement)
            if fill != "mode" or not replacement:
                continue
            t, value, fmt = mode_parsed
        else:
            t, value, fmt = parsed[i]
        if kind in NUMERIC and normalize and t in NUMERIC:
            new = plain(value)
            actions["Normalized numbers"] += new != row[j]
            row[j] = new
        elif kind in ("date", "datetime") and fmt and fmt != "ambiguous":
            actions["Normalized dates"] += value != row[j]
            row[j] = value
    return dict(name=name, type=kind, missing=missing,
                missing_percent=round(100 * missing / max(len(rows), 1), 2),
                unique=len(set(values.values())), outliers=len(unusual),
                outlier_rows=unusual[:10], mixed_rows=mixed[:10],
                ambiguous_rows=ambiguous[:10], date_formats=sorted(formats),
                issues=issues, issue_count=missing + len(mixed) + len(ambiguous)
                + len(unusual) + int(len(formats) > 1))


def repair_thousands(row, width):
    """Join a single split number only when it accounts for all extra fields."""
    size = len(row) - width + 1
    best = None
    for start in range(width):
        end = start + size
        joined = ",".join(row[start:end])
        if number(joined.strip()) is None:
            continue
        # Prefer currency or decimal evidence over adjacent integer columns.
        score = bool(re.search(r"[$€£Rr]", joined)) * 2 + ("." in joined)
        if best is None or score > best[0]:
            best = score, start, end, joined
    if best:
        _, start, end, joined = best
        return row[:start] + [joined] + row[end:]
    return row


def diagnose(path, *, keep_whitespace=False, keep_duplicates=False,
             fill_missing="none", normalize_numbers=True):
    """Return (headers, cleaned rows, JSON-ready report). Statistics precede filling.

    Row numbers refer to original data records starting at 1.
    """
    text, encoding = decode(Path(path).read_bytes())
    if not text.strip():
        raise ValueError("empty CSV file")
    sep = delimiter(text[:65536])
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
    raw = next(reader)
    if not raw:
        raise ValueError("empty header record")
    names, problems = fix_headers(raw)
    width = len(names)
    actions = Counter({"Renamed headers": sum(a != b for a, b in zip(raw, names))})
    rows, ragged, seen = [], [], set()
    duplicates = total = 0
    for i, row in enumerate(reader, 1):
        total += 1
        if sep == "," and len(row) > width:
            row = repair_thousands(row, width)
            if len(row) == width:
                actions["Rejoined split numbers"] += 1
        if len(row) != width:
            ragged.append(i)
            actions["Padded rows" if len(row) < width else "Trimmed rows"] += 1
            row = row[:width] + [""] * max(0, width - len(row))
        for j, cell in enumerate(row):
            stripped = cell.strip()
            if stripped.lower() in MISSING:
                row[j] = ""
                actions["Cleared missing tokens"] += bool(cell)
            elif not keep_whitespace:
                row[j] = re.sub(" {2,}", " ", stripped)
                actions["Trimmed cells"] += cell != row[j]
        key = tuple(row)
        if key in seen:
            duplicates += 1
            if not keep_duplicates:
                actions["Removed duplicates"] += 1
                continue
        seen.add(key)
        rows.append((i, row))
    seen.clear()
    columns = [analyze_column(name, j, rows, fill_missing, normalize_numbers, actions)
               for j, name in enumerate(names)]
    issues = (len(problems) + duplicates + len(ragged) + actions["Trimmed cells"]
              + sum(c["issue_count"] for c in columns))
    score = max(0, round(100 * (1 - issues / ((total + 1) * width))))
    report = dict(encoding=encoding, delimiter=sep, rows=total, cleaned_rows=len(rows),
                  column_count=width, health_score=score, issues_found=issues,
                  duplicates=duplicates, duplicates_removed=actions["Removed duplicates"],
                  missing_cells=sum(c["missing"] for c in columns), columns=columns,
                  header_issues=problems, ragged_count=len(ragged), ragged_rows=ragged[:10],
                  actions=[f"{k}: {v}" for k, v in actions.items() if v])
    return names, [row for _, row in rows], report


def html_report(r):
    cards = "".join(f"<div>{key.replace('_', ' ').title()}<b>{r[key]}</b></div>"
                    for key in ("rows", "column_count", "health_score", "issues_found",
                                "duplicates_removed", "missing_cells"))
    table = ""
    for c in r["columns"]:
        fields = [c["name"], c["type"], f"{c['missing_percent']}%", c["unique"],
                  c["outliers"], " · ".join(c["issues"])]
        table += "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in fields) + "</tr>"
    notes = list(r["header_issues"])
    if r["ragged_count"]:
        notes.append(f"Ragged records ({r['ragged_count']}), examples {r['ragged_rows']}")

    def listing(items):
        return "".join(f"<li>{escape(item)}</li>" for item in items) or "<li>None</li>"

    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>CSV health report</title><style>
body{{font:16px/1.5 system-ui;color:#172f40;background:#f1f6fa;margin:4%}}
section{{display:flex;gap:12px;flex-wrap:wrap}}div{{flex:1;padding:16px;border-radius:10px}}
div,table{{background:white}}b{{display:block;font-size:2rem;color:#00695c}}
table{{border-collapse:collapse;width:100%}}th,td{{padding:10px;text-align:left;
border-bottom:1px solid #ccdbe4;overflow-wrap:anywhere}}th{{background:#173950;color:white}}
</style><body><h1>CSV health report</h1>
<p>Encoding {escape(r['encoding'])} · Delimiter {escape(repr(r['delimiter']))}
· Output rows {r['cleaned_rows']}</p><section>{cards}</section>
<h2>Columns</h2><p>Statistics before filling, after duplicate handling.
Input data rows start at 1, excluding the header. Examples limited to ten per issue.</p>
<table><thead><tr><th>Column</th><th>Type</th><th>Missing %</th><th>Unique</th>
<th>Outliers</th><th>Issues</th></tr></thead>
<tbody>{table}</tbody></table><h2>Header and row issues</h2><ul>{listing(notes)}</ul>
<h2>Actions taken</h2><ul>{listing(r['actions'])}</ul></body></html>"""


def strategy(s):
    if s in ("none", "mean", "median", "mode", "zero") or s.startswith("value:"):
        return s
    raise argparse.ArgumentTypeError("expected none, mean, median, mode, zero or value:X")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Diagnose CSV data and write clean UTF-8 CSV and HTML.")
    parser.add_argument("input", type=Path, help="source CSV with header")
    parser.add_argument("-o", "--output", type=Path, help="clean CSV path (default NAME.cleaned.csv)")
    parser.add_argument("--report", type=Path, help="HTML path (default NAME.report.html)")
    parser.add_argument("--fill-missing", type=strategy, default="none",
                        help="none, mean, median, mode, zero or value:X")
    for flag, help_text in [
        ("keep-whitespace", "preserve whitespace in nonmissing text"),
        ("keep-duplicates", "retain rows that match after whitespace and missing-token cleanup"),
        ("no-normalize-numbers", "preserve numeric formatting (default converts 25%% to 0.25)"),
        ("no-clean", "skip writing CSV"), ("no-report", "skip writing HTML"),
        ("json", "print JSON instead of a terminal summary")]:
        parser.add_argument("--" + flag, action="store_true", help=help_text)
    parser.add_argument("--version", action="version", version=f"csv-doctor {__version__}")
    args = parser.parse_args(argv)
    try:
        source = args.input
        output = args.output or source.with_suffix(".cleaned.csv")
        report = args.report or source.with_suffix(".report.html")
        paths = [source]
        for target, skip in [(output, args.no_clean), (report, args.no_report)]:
            if skip:
                continue
            if any(target.resolve() == p.resolve() or
                   (target.exists() and p.exists() and target.samefile(p)) for p in paths):
                raise ValueError("input and output paths must be distinct")
            paths.append(target)
        headers, rows, r = diagnose(source, keep_duplicates=args.keep_duplicates,
                                   keep_whitespace=args.keep_whitespace,
                                   fill_missing=args.fill_missing,
                                   normalize_numbers=not args.no_normalize_numbers)
        if not args.no_clean:
            with output.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                writer.writerows(rows)
            r["output_path"] = str(output)
        if not args.no_report:
            report.write_text(html_report(r), encoding="utf-8")
            r["report_path"] = str(report)
        if args.json:
            print(json.dumps(r))
        else:
            print(f"{source}  |  {r['encoding']}  |  delimiter {repr(r['delimiter'])}")
            print(f"{r['rows']} rows · {len(headers)} columns · Health {r['health_score']}/100"
                  f" · {r['issues_found']} issues · {r['duplicates']} duplicates"
                  f" · {r['missing_cells']} missing · {r['ragged_count']} ragged")
            print("Input data rows start at 1, excluding the header.")
            if r["ragged_count"]:
                print(f"  Ragged rows (first ten) {r['ragged_rows']}")
            for c in r["columns"]:
                print(f"  {c['name']} ({c['type']})  {c['missing']} missing"
                      f" ({c['missing_percent']}%)  " + " · ".join(c["issues"]))
            for line in r["header_issues"] + r["actions"]:
                print("  " + line)
            for target in paths[1:]:
                print(f"Wrote {target}")
        return 0
    except (OSError, ValueError, csv.Error) as exc:
        print(f"csv-doctor: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
