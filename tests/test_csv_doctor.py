import codecs
import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import csv_doctor as doctor


@pytest.fixture
def source(tmp_path):
    def create(data):
        path = tmp_path / "data.csv"
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path
    return create


@pytest.mark.parametrize("encoding,bom,value", [
    ("utf-8-sig", b"", "東京"), ("utf-8", b"", "東京"),
    ("utf-16-le", codecs.BOM_UTF16_LE, "ç"),
    ("utf-16-be", codecs.BOM_UTF16_BE, "ç"),
    ("cp1252", b"", "café €"), ("latin-1", b"", "café\x81"),
])
def test_encoding(source, encoding, bom, value):
    path = source(bom + f"name;id\n{value};1\n".encode(encoding))
    names, rows, r = doctor.diagnose(path)
    assert names == ["name", "id"]
    assert rows == [[value, "1"]]
    assert r["encoding"] == encoding
    assert r["delimiter"] == ";"
    assert doctor.main([str(path)]) == 0
    assert path.with_suffix(".cleaned.csv").read_bytes().startswith(f"name,id\r\n{value}".encode())


@pytest.mark.parametrize("sep", [",", ";", "\t", "|"])
def test_quotes(source, sep):
    path = source(f'id{sep}note\r\n1{sep}"hello{sep} ""world""\r\nline two"\r\n')
    _, rows, r = doctor.diagnose(path)
    assert r["delimiter"] == sep
    assert rows == [["1", f'hello{sep} "world"\r\nline two']]
    assert doctor.main([str(path)]) == 0
    with path.with_suffix(".cleaned.csv").open(newline="") as f:
        assert list(csv.reader(f))[1:] == rows


def test_headers_and_duplicates(source):
    path = source(" a ,a,,a,a_2\n  hello   there ,2,3,4,5\n" +
                  "  hello   there ,2,3,4,5\nhello there,2,3,4,5\n")
    names, rows, r = doctor.diagnose(path)
    assert names == ["a", "a_2", "column_3", "a_3", "a_2_2"]
    assert len(r["header_issues"]) == 5
    assert rows == [["hello there", "2", "3", "4", "5"]]
    assert r["duplicates_removed"] == 2
    _, rows, r = doctor.diagnose(path, keep_duplicates=True, keep_whitespace=True)
    assert len(rows) == 3 and rows[0][0] == "  hello   there "
    assert r["duplicates"] == 1 and r["duplicates_removed"] == 0


def test_missing(source):
    path = source("id,v\n" + "".join(f"{i},{s}\n" for i, s in enumerate(
        ["", "NA", "N/A", "null", "NULL", "None", "NaN", "-", " ? ", "present"])))
    _, rows, r = doctor.diagnose(path)
    assert all(row[1] == "" for row in rows[:-1])
    assert r["columns"][1]["missing_percent"] == 90
    assert r["missing_cells"] == 9


@pytest.mark.parametrize("strategy,expected", [
    ("none", ["", ""]), ("mean", ["4", ""]), ("median", ["2", ""]),
    ("mode", ["2", "red"]), ("zero", ["0", ""]), ("value:X", ["X", "X"])
])
def test_fill(source, strategy, expected):
    path = source("id,n,color\n1,2,red\n2,2,red\n3,8,blue\n4,NA,?\n")
    assert doctor.main([str(path), "--fill-missing", strategy]) == 0
    with path.with_suffix(".cleaned.csv").open() as f:
        assert list(csv.reader(f))[-1][1:] == expected


def test_money(source):
    path = source('price,rate\n"$1,234.50",5%\n€2,12.5%\n£3,100%\nRs 4,0%\n"(1,234.50)",-5%\n')
    _, rows, r = doctor.diagnose(path)
    assert rows == [["1234.5", "0.05"], ["2", "0.125"], ["3", "1"],
                    ["4", "0"], ["-1234.5", "-0.05"]]
    assert [c["type"] for c in r["columns"]] == ["float", "float"]
    assert doctor.diagnose(path, normalize_numbers=False)[1][0] == ["$1,234.50", "5%"]


def test_types_and_outliers(source):
    path = source("v,flag\n1,true\n2,False\n3,yes\n4,NO\n100,true\nbad,false\n")
    _, rows, r = doctor.diagnose(path)
    v, flag = r["columns"]
    assert flag["type"] == "boolean"
    assert v["type"] == "integer" and v["mixed_rows"] == [6]
    assert v["outliers"] == 1 and v["outlier_rows"] == [5]
    assert rows[-2][0] == "100" and rows[-1][0] == "bad"
    assert 0 <= r["health_score"] < 100


def test_dates(source):
    path = source("day\n2024-01-05\n05/01/2024\nJan 5 2024\n13/01/2024\n01/14/2024\n")
    _, rows, r = doctor.diagnose(path)
    assert [row[0] for row in rows] == [
        "2024-01-05", "05/01/2024", "2024-01-05", "2024-01-13", "2024-01-14"]
    col = r["columns"][0]
    assert col["type"] == "date" and col["ambiguous_rows"] == [2]
    assert "Mixed date formats" in col["issues"]
    assert "Ambiguous" in doctor.html_report(r)


def test_datetime(source):
    _, rows, r = doctor.diagnose(source("time\n2024-02-29 14:25:02\n"))
    assert rows == [["2024-02-29T14:25:02"]]
    assert r["columns"][0]["type"] == "datetime"


def test_ragged(source):
    _, rows, r = doctor.diagnose(source("a,b,c\n1,2\n3,4,5,6\n"))
    assert rows == [["1", "2", ""], ["3", "4", "5"]]
    assert r["ragged_rows"] == [1, 2] and r["missing_cells"] == 1


def test_html_and_defaults(source, capsys):
    path = source("<script>alert(1)</script>,a&b\n<script>bad()</script>,2\n")
    assert doctor.main([str(path), "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["rows"] == 1 and r["health_score"] == 100
    html = path.with_suffix(".report.html").read_text()
    assert "<script>" not in html and "&lt;script&gt;" in html and "a&amp;b" in html
    assert path.with_suffix(".cleaned.csv").read_text() == path.read_text()


def test_switches(source, tmp_path, capsys):
    path = source("name,n\n hi ,$2\n hi ,$2\n")
    assert doctor.main([str(path), "--no-clean", "--no-report"]) == 0
    assert "Health" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [path]
    out, report = tmp_path / "clean.csv", tmp_path / "health.html"
    assert doctor.main([str(path), "--no-report", "-o", str(out), "--keep-whitespace",
                        "--keep-duplicates", "--no-normalize-numbers"]) == 0
    assert out.read_text() == path.read_text()
    assert doctor.main([str(path), "--no-clean", "--report", str(report)]) == 0
    assert report.exists() and len(list(tmp_path.iterdir())) == 3


def test_errors(source, tmp_path, capsys):
    assert doctor.main([str(tmp_path / "absent")]) == 1
    assert doctor.main([str(source(""))]) == 1
    assert doctor.main([str(source('a,b\n"broken,2'))]) == 1
    path = source("v\n1\n")
    assert doctor.main([str(path), "-o", str(path)]) == 1
    assert path.read_text() == "v\n1\n"
    assert "empty" in capsys.readouterr().err


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        doctor.main(["--version"])
    assert info.value.code == 0 and "0.1.0" in capsys.readouterr().out


def test_duplicates_after_cleanup(source):
    path = source("a,b\n hello  there ,NA\nhello there\nhello there,?,extra\nother,x\n")
    _, rows, r = doctor.diagnose(path)
    assert rows == [["hello there", ""], ["other", "x"]]
    assert r["duplicates_removed"] == 2
    assert r["ragged_rows"] == [2, 3]
    assert doctor.diagnose(path, keep_duplicates=True)[2]["duplicates"] == 2


def test_date_order_per_column(source):
    path = source("d,m\n05/01/2024,05/01/2024\n02/02/2024,02/02/2024\n"
                  "13/01/2024,01/14/2024\n05/01/2024,\n,05/01/2024\n")
    _, rows, r = doctor.diagnose(path, fill_missing="mode")
    assert rows[0] == rows[-1] == rows[-2] == ["2024-01-05", "2024-05-01"]
    for col in r["columns"]:
        assert not col["ambiguous_rows"]
        assert "Mixed date formats" not in col["issues"]


def test_no_date_order_evidence(source):
    _, rows, r = doctor.diagnose(source("d\n06/02/2024\n02/02/2024\n"))
    assert rows == [["06/02/2024"], ["2024-02-02"]]
    col = r["columns"][0]
    assert col["ambiguous_rows"] == [1]
    assert "Mixed date formats" not in col["issues"]


def test_input_row_numbers_and_html(source, capsys):
    path = source('d,note\n06/02/2024,"a\nb"\n06/02/2024,"a\nb"\n07/03/2024\n')
    assert doctor.main([str(path)]) == 0
    terminal = capsys.readouterr().out
    html = path.with_suffix(".report.html").read_text()
    for output in (terminal, html):
        assert "data rows start at 1" in output
        assert "Ambiguous dates kept (2), rows 1, 3" in output
        assert "[3]" in output
    assert html.count("<th>") == html.count("</th>") == 6
    assert "</th></tr></thead>" in html
    assert doctor.main([str(path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ragged_rows"] == [3]
    assert report["columns"][0]["ambiguous_rows"] == [1, 3]


def test_rejoin_thousands(source):
    path = source("id,price,flag\n3,Rs 1,100.00,no\n4,1,234,567,yes\n"
                  '4,"1,234,567",yes\n5,12,34,no\n')
    _, rows, r = doctor.diagnose(path)
    assert rows == [["3", "1100", "no"], ["4", "1234567", "yes"], ["5", "12", "34"]]
    assert r["ragged_rows"] == [4]
    assert r["duplicates_removed"] == 1
    assert doctor.diagnose(path, normalize_numbers=False)[1][0][1] == "Rs 1,100.00"


def test_no_partial_or_noncomma_repair(source):
    for sep in (",", ";"):
        path = source("a,b\n1,234,extra,tail\n" if sep == "," else "a;b\n1;234;extra\n")
        _, rows, r = doctor.diagnose(path)
        assert rows == [["1", "234"]]
        assert r["ragged_rows"] == [1]
