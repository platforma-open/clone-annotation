"""Checks for the table reader in src/read_table.py.

Run it by hand from this directory. Needs openpyxl, as the reader does:

    python3 test_read_table.py

Every table is invented.
"""

import gzip
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile

from openpyxl import Workbook

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
import read_fasta  # noqa: E402
spec = importlib.util.spec_from_file_location("read_table", HERE / "src" / "read_table.py")
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append("%s\n     got  %r\n     want %r" % (name, got, want))


VH = "MKWVTFISLLFLFSSAYSRGVFRRDAHKSEVAHRFKDLGEENFKALVLIAFAQ"
VL = "QYLQQCPFEDHVKLVNEVTEFAKTCVADESAENCDKSLHTLFGDKLCTVATLR"
NT = "GATTACAGATTACAGGCATCGATCGGATCTAGCTAGGATCGATTTCAGGCATC"

TMP = pathlib.Path(tempfile.mkdtemp())


def table_file(content):
    path = TMP / "table"
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def load(content):
    return reader.load_table(table_file(content))


def error_of(content):
    try:
        load(content)
    except reader.TableError as e:
        return str(e)
    return None


def workbook(*rows, more_sheets=0):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    for _ in range(more_sheets):
        book.create_sheet()
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_formats():
    want = (["ID", "VH", "Note"], [["a", VH, "x, y"], ["b", VL, ""]])

    def same(name, content):
        t = load(content)
        check(name, (t.headers, t.rows), want)

    csv_text = 'ID,VH,Note\na,%s,"x, y"\nb,%s,\n' % (VH, VL)
    same("comma", csv_text)
    same("tab", "ID\tVH\tNote\na\t%s\tx, y\nb\t%s\t\n" % (VH, VL))
    same("semicolon", "ID;VH;Note\na;%s;x, y\nb;%s;\n" % (VH, VL))
    same("byte order mark", b"\xef\xbb\xbf" + csv_text.encode())
    same("utf-16, as Excel saves Unicode text", csv_text.encode("utf-16"))
    same("gzip", gzip.compress(csv_text.encode()))
    same("windows line ends", csv_text.replace("\n", "\r\n"))
    same("short rows and blank lines", "ID,VH,Note\n\na,%s,\"x, y\"\n,,\nb,%s\n" % (VH, VL))
    same("a title above the header", "My panel\n\n" + csv_text)
    same("workbook", workbook(["ID", "VH", "Note"], ["a", VH, "x, y"], ["b", VL, None]))
    same("workbook with a title", workbook(["My panel"], [], ["ID", "VH", "Note"],
                                           ["a", VH, "x, y"], ["b", VL]))
    check("decimal commas do not read as the separator",
          load("ID;OD;CV\na;1,5;2,5\nb;1,6;2,6\n").headers, ["ID", "OD", "CV"])
    notes = "".join("c%d\t%s\tbinds A, B, C, D, E\n" % (i, VH) for i in range(8))
    check("commas in a text column do not split a tab table",
          load("ID\tVH\tNote\n" + notes).headers, ["ID", "VH", "Note"])
    check("nor a semicolon table with decimal commas",
          load("ID;OD;Note\n" + "a;1,5;x, y, z, w\n" * 8).headers, ["ID", "OD", "Note"])
    for encoding in ("utf-16-le", "utf-16-be"):
        same("%s without its mark" % encoding, csv_text.encode(encoding))
    check("a letter outside utf-8", load("ID,Note\na,caf\xe9\n".encode("cp1252")).rows,
          [["a", "caf\xe9"]])


def test_row_numbers():
    check("blank lines and the title count", load("T\nID,V\n\na,1\n\nb,2\n").numbers, [4, 6])
    check("a cell over two lines", load('ID,V\na,"1\n2"\nb,3\n').numbers, [2, 4])
    check("workbook", load(workbook(["T"], ["ID", "V"], [], ["a", 1])).numbers, [4])


def test_workbook_cells():
    import datetime
    t = load(workbook(["ID", "a", "b", "c", "d", "e"],
                      [7, 3.0, 0.25, True, datetime.date(2026, 1, 2), "001"], more_sheets=2))
    check("values", t.rows, [["7", "3", "0.25", "TRUE", "2026-01-02T00:00:00", "001"]])
    check("sheets", (t.sheet, t.sheets), ("Sheet", 3))


def test_unusable():
    check("empty", error_of("")[:16], "No columns found")
    check("one column", error_of("ID\na\nb\n")[:16], "No columns found")
    check("header only", error_of("ID,VH\n"), "The table has a header and no rows.")
    check("old excel", "Save it as .xlsx" in error_of(reader.XLS_MAGIC + b"rest"), True)
    check("broken workbook", error_of(reader.XLSX_MAGIC + b"rest")[:31],
          "The workbook cannot be opened. ")
    check("broken gzip", error_of(b"\x1f\x8bnope"), "The gzip file is damaged.")
    wide = error_of("ID,VH\n1,a,x\n2,b,y\n")
    check("row names without a header", wide[:34], "Row 2 has more cells than the head")
    check("the other cause is named too", "a cell that holds a comma" in wide, True)
    check("empty cells past the header are no shift", error_of("ID,VH\na,x,,\n"), None)
    check("nor is a column without a header", error_of("ID,VH,\na,x,note\n"), None)
    check("empty workbook", error_of(workbook()),
          'The sheet "Sheet" has no header row with at least two columns.')
    check("a readme before the table", error_of(workbook(["Read me"], more_sheets=1)),
          'Only the first of the 2 sheets is read. The sheet "Sheet" has no header row with at '
          "least two columns.")
    check("a cell over the limit", error_of("ID,VH\na,%s\n" % ("A" * (reader.csv.field_size_limit() + 1)))[:27],
          "The table cannot be read: f")


def test_types():
    for values, want in [
        (["1", "-2"], "Long"), (["1", "2.5"], "Double"), (["1e-3", ".5"], "Double"),
        (["1", "n/a"], "Long"), (["1", "low"], "String"), (["NA"], "String"), ([], "String"), (["001", "002"], "String"),
        (["nan"], "String"), (["1_000"], "String"), (["9" * 19], "Double"), (["0"], "Long"),
    ]:
        check("type of %s" % values, reader.column_type(values), want)
    late = load("ID,OD\n" + "a,1\n" * 500 + "b,low\n")
    check("the last row counts", reader.describe_columns(late)["types"]["OD"], "String")


def test_columns():
    got = reader.describe_columns(load(
        "ID,VH,DNA,CDR3,Mostly,Dup,Dup,OD,\n"
        + "a,%s,%s,CARDYW,%s,1,2,1.5,\n" % (VH, NT, VH)
        + "b,%s,%s,CARDYW,short,1,2,,\n" % (VL.lower(), NT, )
        + "c,,%s,CARDYW,%s,1,2,2,\n" % (NT, VL)))
    check("columns", got, {
        "headers": ["ID", "VH", "DNA", "CDR3", "Mostly", "OD"],
        "types": {"ID": "String", "VH": "String", "DNA": "String", "CDR3": "String",
                  "Mostly": "String", "OD": "Double"},
        # `Mostly` holds sequences in two rows of three, under the share.
        "aminoAcid": ["VH"], "nucleotide": ["DNA"], "repeatedHeaders": ["Dup"], "rows": 3,
        "withoutHeader": 0})
    check("a column with values and no header is counted",
          reader.describe_columns(load("ID,,,VH\na,x,,%s\n" % VH))["withoutHeader"], 1)
    ambiguous = reader.describe_columns(load("ID,DNA\n" + "a,%sRYK\n" % NT * 3))
    check("bases with ambiguous letters are bases",
          (ambiguous["nucleotide"], ambiguous["aminoAcid"]), (["DNA"], []))
    check("NA is no value of a sequence column",
          reader.describe_columns(load("ID,VL\n" + "a,%s\n" % VL * 2 + "b,NA\n" * 3))["aminoAcid"],
          ["VL"])


NAMED = {"identity": {"kind": "name", "column": "ID"}, "chains": "heavyLight",
         "sequences": {"heavy": "VH", "light": "VL"}}


def mapped(lines, mapping=None, amino_acid=True, header="ID,VH,VL,OD"):
    return reader.map_rows(load("\n".join([header] + lines)), mapping or NAMED, amino_acid)


def test_rows():
    rows = mapped([
        "a,%s,%s,1" % (VH, VL),
        "b,%s,,1" % VH,
        "c,,%s,1" % VL,
        "d,,N/A,1",
        ",%s,%s,1" % (VH, VL),
        "a,%s,%s,1" % (VH, VL),
        "e,%s,%s,1" % (VH, VL),
        "e,%s,%s,2" % (VH, VL),
        "f,%s,%s,1" % (VH, NT),
        "d,%s,%s,1" % (VH, VL),
    ])
    check("issues", [m["issue"] for m in rows],
          [None, "missing", "missing", "noSequence", "noId", "repeat", "conflict", "conflict",
           "unreadable", None])
    check("report", reader.check_rows(rows, "heavyLight"), {
        "rows": 10,
        # a, b, c, e, f and the second d: the first d holds nothing to clash with.
        "clones": 6,
        "conflictingIds": {"count": 1, "ids": ["e"]},
        "noId": {"count": 1, "rows": [6]},
        "noSequence": {"count": 1, "rows": [5]},
        "repeats": {"count": 1, "rows": [7]},
        "missing": {"heavy": {"count": 1, "rows": [4]}, "light": {"count": 1, "rows": [3]}},
        "unreadable": {"count": 1, "rows": [10]},
        "absent": []})


def test_a_chain_no_row_has():
    absent = lambda *lines: reader.check_rows(mapped(list(lines)), "heavyLight")["absent"]
    check("named", absent("a,%s,,1" % VH, "b,%s,NA,1" % VL, "c,,,1"), ["light"])
    check("one row has it", absent("a,%s,,1" % VH, "b,%s,%s,1" % (VH, VL)), [])
    check("one row has it, unreadable", absent("a,%s,,1" % VH, "b,%s,%s1,1" % (VH, VL)), [])
    check("no rows with a sequence", absent("a,,,1"), [])


def test_preview():
    lines = ["ID,VH,VL,OD,Note", "a,%s,%s,1.5,x" % (VH, VL), "b,%s,%s1,,y" % (VH, VL)]
    table = load("\n".join(lines))
    properties = [{"column": "Note", "type": "String"}, {"column": "OD", "type": "Double"}]
    rows = reader.map_rows(table, NAMED, True)
    check("preview", reader.preview_rows(table, rows, properties), [
        {"row": 2, "plate": "", "name": "a", "issue": None, "unreadable": [],
         "lengths": {"heavy": len(VH), "light": len(VL)}, "values": ["x", "1.5"]},
        {"row": 3, "plate": "", "name": "b", "issue": "unreadable", "unreadable": ["light"],
         "lengths": {"heavy": len(VH)}, "values": ["y", ""]}])


def test_a_copy_of_a_conflicting_row():
    rows = mapped(["a,%s,%s,1" % (VH, VL), "a,%s,%s,2" % (VH, VL), "a,%s,%s,1" % (VH, VL)])
    check("the copy repeats, the others clash", [m["issue"] for m in rows],
          ["conflict", "conflict", "repeat"])


def test_an_id_on_a_whole_and_a_partial_row():
    for partial in (VH + ",", "," + VL):
        rows = mapped(["a,%s,%s,1" % (VH, VL), "a,%s,1" % partial])
        check("neither row is dropped in silence", [m["issue"] for m in rows],
              ["conflict", "conflict"])


def test_wells():
    mapping = {"identity": {"kind": "well", "wellColumn": "Well", "plateColumn": "Plate"},
               "chains": "heavy", "sequences": {"heavy": "VH"}}
    lines = ["P1,a01,%s" % VH, "P2,A1,%s" % VH, "P1,A1,%s" % VL, "P1,,%s" % VL]
    rows = mapped(lines, mapping, header="Plate,Well,VH")
    check("one well however it is written, on one plate", [m["issue"] for m in rows],
          ["conflict", None, "conflict", "noId"])
    check("the id names the plate", reader.check_rows(rows, "heavy")["conflictingIds"]["ids"], ["P1 A1"])
    no_plate = dict(mapping, identity={"kind": "well", "wellColumn": "Well"})
    check("without a plate all three are one well",
          [m["issue"] for m in mapped(lines[:3], no_plate, header="Plate,Well,VH")],
          ["conflict"] * 3)


def test_alphabets():
    one = {"identity": {"kind": "name", "column": "ID"}, "chains": "detect",
           "sequences": {"single": "Seq"}}

    def read(sequence, amino_acid):
        m = mapped(["a," + sequence], one, amino_acid, "ID,Seq")[0]
        return m["issue"], m["sequences"].get("single")

    check("protein", read(VH, True), (None, VH))
    check("spaces, gaps, case and stops", read(" mkw-v.t_ ", True), (None, "MKWVT*"))
    check("bases in an amino-acid table", read(NT, True), ("unreadable", None))
    check("ambiguous bases in an amino-acid table", read(NT + "RYK", True), ("unreadable", None))
    check("protein in a nucleotide table", read(VH, False), ("unreadable", None))
    check("ambiguous bases", read(NT + "RYN", False), (None, NT + "RYN"))
    check("NA is no sequence", read("NA", True), ("noSequence", None))


def test_mapping_against_another_table():
    for header, want in [("ID,VH,OD", 'The table has no column "VL".'),
                         ("ID,VH,VL,VL", 'The table has 2 columns named "VL".')]:
        try:
            mapped([",".join("abcd"[:header.count(",") + 1])], header=header)
            check(header, None, want)
        except reader.TableError as e:
            check(header, str(e), want)


def test_command_line():
    """The modes before Run end well whatever the table holds, and the key comes back."""
    os.chdir(TMP)
    read = lambda name: json.loads(pathlib.Path(name).read_text(encoding="utf-8"))
    good = "ID,VH,VL\na,%s,%s\n" % (VH, VL)
    for content, mapping, error in [
        (good, NAMED, None),
        ("", NAMED, "No columns found"),
        ("ID,VH\na,b\n", NAMED, "The table has no column"),
    ]:
        path = str(table_file(content))
        check("columns exit", reader.main(["", "--columns", path]), 0)
        check("columns error", "error" in read("columns.json"), content == "")
        (TMP / "request.json").write_text(json.dumps(
            {"key": "kéy", "mapping": dict(mapping, properties=[]), "aminoAcid": True}))
        check("check exit", reader.main(["", "--check", path, "request.json"]), 0)
        check("preview exit", reader.main(["", "--preview", path, "request.json"]), 0)
        result = read("check_result.json")
        check("key", result["key"], "kéy")
        check("check error", (result.get("error") or "")[:len(error or "")], error or "")
        check("rows key", read("rows.json")["key"], "kéy")
        check("rows file", len(read("rows.json")["rows"]), 0 if error else 1)
        check("rows total", read("rows.json")["total"], 0 if error else 1)


def test_long_tables_are_cut_where_the_window_reads_them():
    os.chdir(TMP)
    count = reader.MAX_PREVIEW + 5
    path = str(table_file("ID,VH,VL\n" + "".join("c%d,%s,%s\n" % (i, VH, VL) for i in range(count))))
    (TMP / "request.json").write_text(json.dumps(
        {"key": "k", "mapping": dict(NAMED, properties=[]), "aminoAcid": True}))
    reader.main(["", "--preview", path, "request.json"])
    rows = json.loads((TMP / "rows.json").read_text())
    check("rows and total", (len(rows["rows"]), rows["total"]), (reader.MAX_PREVIEW, count))
    names = ["n%d" % i for i in range(reader.MAX_LISTED + 2)]
    check("a long list says how much is left out", reader.shortened(names)[-2:],
          ["n%d" % (reader.MAX_LISTED - 1), "and 2 more"])
    check("a short one is whole", reader.shortened(names[:3]), names[:3])


def run(content, mapping, amino_acid=True, sheet=()):
    """What a run makes of a table: its files by name, or why it stops."""
    os.chdir(TMP)
    request = {"mapping": dict({"properties": []}, **mapping), "aminoAcid": amino_acid,
               "label": "panel.csv", "sheet": list(sheet)}
    (TMP / "request.json").write_text(json.dumps(request))
    try:
        reader.main(["", "--read", str(table_file(content)), "request.json"])
    except SystemExit as e:
        return str(e)
    out = {n: json.loads((TMP / (n + ".json")).read_text())
           for n in ("report", "table_properties", "clones_without", "values_without")}
    out["frames"] = (TMP / "frames.fasta").read_text()
    out["nucleotide"] = (TMP / "sequences.fasta").read_text()
    return out


def test_run_gives_what_a_fasta_gives():
    """The same sequences in a FASTA and in a table go on as the same records."""
    fasta = TMP / "fasta"
    fasta.mkdir(exist_ok=True)
    for amino_acid, one, two in [(True, VH, VL), (False, NT * 4, NT[::-1] * 4)]:
        (fasta / "t0").write_text(">a_H\n%s\n>a_L\n%s\n" % (one, two))
        plan = [{"plate": "panel.csv", "well": "a", "chain": chain, "pairKey": "a", "extra": 0,
                 "recordIndex": i, "forward": "t0"} for i, chain in enumerate(("heavy", "light"))]
        sequences, _, _, nucleotides, frames = read_fasta.build(
            plan, {"t0": {"path": "t0", "plate": "a"}}, fasta, True, amino_acid)
        got = run("ID,VH,VL\na,%s,%s\n" % (one, two), NAMED, amino_acid)
        check("frames", got["frames"], "".join(frames))
        check("nucleotide", got["nucleotide"], "".join(nucleotides))
        drop = lambda s: {k: v for k, v in s.items() if k != "reads"}
        check("sequences", [drop(s) for s in got["report"]["sequences"]],
              [drop(s) for s in sequences])


def test_run_keeps_every_row_in_the_report():
    got = run("\n".join(["ID,VH,VL", "a,%s,%s" % (VH, VL), "a,%s,%s" % (VH, VL), ",%s,%s" % (VH, VL),
                         "b,,", "c,%s," % VH, "d,%s,%s" % (VH, VL + "1?")]), NAMED)
    report = got["report"]
    check("sequences", [(s["well"], s["chain"], s.get("length"), s.get("reason"))
                        for s in report["sequences"]],
          [("a", "heavy", 53, None), ("a", "light", 53, None), ("c", "heavy", 53, None),
           ("d", "heavy", 53, None), ("d", "light", None, "Has letters that are not amino acids")])
    check("set aside", [(s["path"], s["reason"]) for s in report["setAside"]],
          [("Row 3", "Repeats an earlier row"), ("Row 4", "No ID"), ("Row 5", "No sequence"),
           ("Row 7, light", "Has letters that are not amino acids")])
    check("the unreadable one has no protein", got["frames"].count(">"), 4)


def test_run_keeps_two_ids_with_equal_sequences():
    got = run("ID,VH,VL\na,%s,%s\nb,%s,%s\n" % (VH, VL, VH, VL), NAMED)
    check("a pair for each id", [(s["pairKey"], s["chain"]) for s in got["report"]["sequences"]],
          [("a", "heavy"), ("a", "light"), ("b", "heavy"), ("b", "light")])
    check("a protein for each", got["frames"].count(">"), 4)
    check("none is a repeat", got["report"]["setAside"], [])


def test_run_reads_rna_as_dna():
    mapping = dict(NAMED, chains="heavy", sequences={"heavy": "VH"})
    got = run("ID,VH\na,%s\n" % NT.replace("T", "U"), mapping, amino_acid=False)
    check("rna", got["nucleotide"], ">s00000\n%s\n" % NT)


def test_run_properties():
    mapping = dict(NAMED, properties=[{"column": "OD", "type": "Double"},
                                      {"column": "Note", "type": "String"}])
    lines = ["ID,VH,VL,OD,Note", "a,%s,%s,+1.5,None" % (VH, VL), "b,%s,%s,N/A,x" % (VH, VL),
             ",%s,%s,9,y" % (VH, VL)]
    check("values", run("\n".join(lines), mapping)["table_properties"],
          [{"name": "OD", "type": "Double", "values": {"a": "1.5"}},
           # A word that stands for no number can still be a label.
           {"name": "Note", "type": "String", "values": {"a": "None", "b": "x"}}])
    check("text in a number column", run("\n".join(lines + ["c,%s,%s,high," % (VH, VL)]), mapping),
          'The table cannot be used. The column "OD" was mapped as a number, but row 5 holds '
          '"high". Map the columns of this table again.')


def test_gene_names():
    for cell, gene, calls in [
        ("IGHV3-23*01", "v", ["IGHV3-23*01"]),
        ("IGHV3-23", "v", ["IGHV3-23"]),
        ("IGHV3-23*01,IGHV3-23D*01, IGHV3-23*01", "v", ["IGHV3-23*01", "IGHV3-23D*01"]),
        ("Homsap IGHV3-23*01 F, or Homsap IGHV3-23D*01 F", "v", ["IGHV3-23*01", "IGHV3-23D*01"]),
        ("hIGKJ4*01", "j", ["IGKJ4*01"]),
        ("TRAV29/DV5*01", "v", ["TRAV29/DV5*01"]),
        ("IGHV1/OR15-1*01", "v", ["IGHV1/OR15-1*01"]),
        ("IGHV3-23*01 IGHJ4*02", "j", ["IGHJ4*02"]),
        ("IGHV3-23*01/IGHJ4*02", "v", ["IGHV3-23*01"]),
        ("IGHV(III)-2-1*01", "v", ["IGHV(III)-2-1*01"]),
        # Another spelling is the scientist's own, so it stays as it is.
        ("VH3-23", "v", ["VH3-23"]),
        ("", "v", []), ("N/A", "v", []), ("-", "v", []),
    ]:
        check("%s of %r" % (gene, cell), reader.gene_calls(cell, gene), calls)


def test_run_genes():
    mapping = dict(NAMED, genes={"heavy": {"v": "V", "j": "J"}, "light": {"v": "LV"}})
    lines = ["ID,VH,VL,V,J,LV", "a,%s,%s,IGHV3-23*01,IGHJ4,IGKV1-39" % (VH, VL),
             ",%s,%s,IGHV9-9,IGHJ9,IGKV9-9" % (VH, VL), "b,%s,%s,,IGHJ6,NA" % (VH, VL)]
    got = run("\n".join(lines), mapping)
    check("each sequence has its row's genes", [s["genes"] for s in got["report"]["sequences"]],
          [{"v": ["IGHV3-23*01"], "j": ["IGHJ4"]}, {"v": ["IGKV1-39"]},
           {"v": [], "j": ["IGHJ6"]}, {"v": []}])
    plain = run("\n".join(lines), NAMED)
    check("none without a gene column",
          any("genes" in s for s in plain["report"]["sequences"]), False)
    check("a gene column that is not there",
          run("ID,VH,VL\na,%s,%s" % (VH, VL), mapping),
          'The table cannot be used. The table has no column "V".')


def test_run_by_well_joins_the_sheet():
    mapping = {"identity": {"kind": "well", "wellColumn": "W", "plateColumn": "P"},
               "chains": "detect", "sequences": {"single": "Seq"},
               "properties": [{"column": "OD", "type": "Long"}]}
    sheet = [{"name": "KD", "type": "Double", "values": {"P1\0A1": "3", "P2\0H12": "4"}}]
    got = run("P,W,Seq,OD\nP1,a01,%s,7\n,B2,%s,8\n" % (VH, VL), mapping, sheet=sheet)
    check("places", [(s["plate"], s["well"], s["chain"], s["pairKey"])
                     for s in got["report"]["sequences"]],
          [("P1", "A1", "", "P1\0A1"), ("", "B2", "", "\0B2")])
    check("plate of a read", [r["plate"] for r in got["report"]["reads"]], ["P1", "No plate"])
    check("properties", got["table_properties"][0]["values"], {"P1\0A1": "7", "\0B2": "8"})
    check("not in the sheet", got["clones_without"], ["B2"])
    check("not in the table", got["values_without"], ["P2 H12"])
    check("no sheet", run("P,W,Seq,OD\nP1,a01,%s,7\n" % VH, mapping)["clones_without"], [])


def test_run_stops():
    head = "ID,VH,VL\n"
    check("conflict", run(head + "a,%s,%s\na,%s,%s\n" % (VH, VL, VL, VH), NAMED),
          "The table cannot be used. The same ID is on rows that differ: a. "
          "Each ID must name one clone.")
    check("nothing", run(head + "a,,\n,%s,%s\n" % (VH, VL), NAMED),
          "The table cannot be used. No row has both an ID and a sequence.")
    check("another file", run("ID,H\na,%s\n" % VH, NAMED),
          'The table cannot be used. The table has no column "VH".')


for name, test in sorted(globals().copy().items()):
    if name.startswith("test_"):
        test()

if FAILURES:
    raise SystemExit("FAILED\n" + "\n".join(FAILURES))
print("ok")
