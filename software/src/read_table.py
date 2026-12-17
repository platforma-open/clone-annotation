"""Read a table (CSV, TSV, TXT or XLSX) that holds one clone per row.

Usage: read_table.py --columns <table>
       read_table.py --check <table> <request.json>
       read_table.py --preview <table> <request.json>
       read_table.py --read <table> <request.json>

`--columns` says what the table holds, for the import dialog to offer. `--check` says
which rows a mapping turns into clones and which it does not, and `--preview` lists the
rows for the Files page. These run before Run, so a table that cannot be read is an answer
(`error`, or no rows), not a failed step.

`--read` is the run. It writes the same files as read_fasta.py, so the steps after it do
not know that the sequences came from a table. Here a table that cannot be read fails.

The format is read from the content, never from the file name. Gzip is undone first.
"""

import csv
import gzip
import io
import json
import pathlib
import re
import sys

from read_fasta import six_frames

GZIP_MAGIC = b"\x1f\x8b"
XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0"

# In order of preference when two fit a table equally well.
SEPARATORS = {"\t": "tab", ",": "comma", ";": "semicolon"}
# Rows read to tell the separator.
SNIFF_ROWS = 100

# The csv module refuses a longer cell; the default of 128 KB is kept off by a long note.
csv.field_size_limit(16 * 1024 * 1024)

# Eighteen digits always fit a 64-bit integer. A leading zero makes a label, not a number.
LONG = re.compile(r"[+-]?(0|[1-9]\d{0,17})")
DOUBLE = re.compile(r"[+-]?((0|[1-9]\d*)(\.\d*)?|\.\d+)([eE][+-]?\d+)?")

AMINO_ACIDS = re.compile(r"[ACDEFGHIKLMNPQRSTVWYX*]+")
# With the letters for ambiguous bases. Most are amino-acid letters too, so this one is asked
# first. A variable domain of amino acids always has letters outside it.
NUCLEOTIDES = re.compile(r"[ACGTUNRYSWKMBDHV]+")

# A shorter value is no variable domain: an accession, a clone name, a CDR3.
MIN_SEQUENCE = 50
# One truncated entry in a real panel does not disqualify its column.
MIN_SEQUENCE_SHARE = 0.8

# How tables write an absent value. NA would otherwise read as two amino acids, and would
# turn a column of numbers into text.
NO_VALUE = {"", "NA", "N/A", "#N/A", "NAN", "NONE", "NULL"}

# A gene name in the IMGT spelling, with or without its allele, inside a cell that can say
# more: "Homsap IGHV3-23*01 F, or Homsap IGHV3-23D*01 F".
# A slash is part of a name only before OR and DV: "IGHV1/OR15-1", "TRAV29/DV5".
GENE_NAME = {"v": re.compile(r"(?:IG[HKL]|TR[ABDG])V(?:\([IVX]+\))?[\w*-]*(?:/(?:OR|DV)[\w*-]*)?"),
             "j": re.compile(r"(?:IG[HKL]|TR[ABDG])J[\w*-]*")}

# What the QC page calls a set without plates. The same word as in annotate.py.
NO_PLATE = "No plate"

SLOTS = {"heavyLight": ["heavy", "light"], "heavy": ["heavy"], "light": ["light"],
         "detect": ["single"]}

# Rows that make no clone, and what the report says of them.
SET_ASIDE = {"noId": "No ID", "noSequence": "No sequence", "repeat": "Repeats an earlier row"}

# Row numbers and ids named per problem. The counts are always complete.
MAX_EXAMPLES = 10
# The lists for the QC page travel as inline values, which have a limit of 3 MiB.
MAX_LISTED = 1000
# The Files page reads its rows into the window.
MAX_PREVIEW = 10000


class TableError(Exception):
    """Why a table cannot be used, worded for the scientist."""


class Table:
    """A header and its rows as text. `numbers` are the rows' places in the file, from 1."""

    def __init__(self, headers, rows, numbers, sheet=None, sheets=None):
        self.headers = headers
        self.rows = rows
        self.numbers = numbers
        self.sheet = sheet
        self.sheets = sheets


def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    # UTF-16 with no mark at its start passes for UTF-8 with a zero byte beside each letter.
    if b"\0" in data[:2]:
        return data.decode("utf-16-be" if data[:1] == b"\0" else "utf-16-le", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def parse_delimited(text, separator):
    """Each record with the line it starts on. A quoted cell may span lines."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator)
    start = 1
    for row in reader:
        yield start, row
        start = reader.line_num + 1


def guess_separator(text):
    """The separator that splits the most rows, and among equals the most regularly. The
    count of rows comes first: commas in a text column can give more cells than the
    table's own separator, but the header does not have them."""
    best, best_score, failed = None, (0, 0), None
    for separator in SEPARATORS:
        widths = []
        try:
            for _, row in parse_delimited(text, separator):
                if any(cell.strip() for cell in row):
                    widths.append(len(row))
                if len(widths) == SNIFF_ROWS:
                    break
        except csv.Error as e:
            failed = e
            continue
        split = [width for width in widths if width > 1]
        for width in set(split):
            score = (len(split), width * split.count(width))
            if score > best_score:
                best, best_score = separator, score
    if best is None and failed is not None:
        raise TableError("The table cannot be read: %s." % failed)
    return best


def cell_text(value):
    """A workbook cell as text. A date is written the ISO way, however the sheet shows it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value).strip()


def read_workbook(data):
    # Imported here: a delimited table must not depend on it.
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        raise TableError("The workbook cannot be opened. It may be damaged or locked with a "
                         "password.") from e
    if not book.worksheets:
        raise TableError("The workbook has no sheet with cells.")
    sheet = book.worksheets[0]
    # The stored size is wrong in files some tools write, and would cut the sheet.
    sheet.reset_dimensions()
    records = [(i, [cell_text(v) for v in row])
               for i, row in enumerate(sheet.iter_rows(values_only=True), 1)]
    return records, sheet.title, len(book.worksheets)


def load_table(path):
    data = pathlib.Path(path).read_bytes()
    if data[:2] == GZIP_MAGIC:
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError) as e:
            raise TableError("The gzip file is damaged.") from e
    if data[:4] == XLS_MAGIC:
        raise TableError("This is an old Excel file (.xls) or a workbook locked with a password. "
                         "Save it as .xlsx without a password.")
    sheet = sheets = separator = None
    subject = "The table"
    if data[:4] == XLSX_MAGIC:
        records, sheet, sheets = read_workbook(data)
        subject = 'The sheet "%s"' % sheet
        if sheets > 1:
            subject = "Only the first of the %d sheets is read. %s" % (sheets, subject)
    else:
        text = decode(data)
        separator = guess_separator(text)
        if separator is None:
            raise TableError("No columns found. The file must be a table separated by commas, "
                             "tabs or semicolons, or an .xlsx workbook.")
        try:
            records = [(line, [cell.strip() for cell in row])
                       for line, row in parse_delimited(text, separator)]
        except csv.Error as e:
            raise TableError("The table cannot be read: %s." % e) from e

    # A title line or a blank one often stands above the header; neither has two cells.
    start = next((i for i, (_, row) in enumerate(records) if sum(map(bool, row)) > 1), None)
    if start is None:
        raise TableError("%s has no header row with at least two columns." % subject)
    headers = records[start][1]
    width = len(headers)
    while headers and not headers[-1]:
        headers.pop()
    rows, numbers = [], []
    for number, row in records[start + 1:]:
        if any(row):
            # A delimited row wider than the header may be shifted against it: R writes
            # row names without a header cell. A workbook's cells cannot shift.
            if sheet is None and any(row[width:]):
                raise TableError("Row %d has more cells than the header, so its values may sit "
                                 "under the wrong columns. Put quotes around a cell that holds a "
                                 "%s, or give every column a header."
                                 % (number, SEPARATORS[separator]))
            rows.append((row + [""] * len(headers))[:len(headers)])
            numbers.append(number)
    if not rows:
        raise TableError("%s has a header and no rows." % subject)
    return Table(headers, rows, numbers, sheet, sheets)


def clean_sequence(text):
    """A sequence as one upper-case word: no spaces, no alignment gaps. Some tools write
    a stop codon as an underscore."""
    word = re.sub(r"\s+", "", text).upper()
    if word in NO_VALUE:
        return ""
    return re.sub(r"[-.]", "", word).replace("_", "*")


def is_readable(sequence, amino_acid):
    """Whether a sequence is written in the alphabet the table was declared in."""
    if not amino_acid:
        return NUCLEOTIDES.fullmatch(sequence) is not None
    if len(sequence) >= MIN_SEQUENCE and NUCLEOTIDES.fullmatch(sequence):
        return False
    return AMINO_ACIDS.fullmatch(sequence) is not None


def gene_calls(text, gene):
    """The genes a cell names, each once. A cell in another spelling is taken whole."""
    text = text.strip()
    if text.upper() in NO_VALUE or not re.search(r"\w", text):
        return []
    return list(dict.fromkeys(GENE_NAME[gene].findall(text))) or [text]


def column_type(values):
    """The type every value fits. Absent values say nothing; a column of them is text."""
    values = [v for v in values if v.upper() not in NO_VALUE]
    if not values:
        return "String"
    if all(LONG.fullmatch(v) for v in values):
        return "Long"
    return "Double" if all(DOUBLE.fullmatch(v) for v in values) else "String"


def sequence_kind(values):
    """`aminoAcid` or `nucleotide` for a column of variable domains, else None."""
    values = [v for v in values if v.upper() not in NO_VALUE]
    if not values:
        return None
    nucleotide = amino_acid = 0
    for value in values:
        sequence = clean_sequence(value)
        if len(sequence) < MIN_SEQUENCE:
            continue
        if NUCLEOTIDES.fullmatch(sequence):
            nucleotide += 1
        elif AMINO_ACIDS.fullmatch(sequence):
            amino_acid += 1
    if nucleotide / len(values) >= MIN_SEQUENCE_SHARE:
        return "nucleotide"
    return "aminoAcid" if amino_acid / len(values) >= MIN_SEQUENCE_SHARE else None


def repeated_headers(headers):
    return sorted({h for h in headers if h and headers.count(h) > 1})


def describe_columns(table):
    """What the table holds, read from every row: a value on the last one can settle a
    column's type. A header used twice names no single column, so it is not offered."""
    repeated = repeated_headers(table.headers)
    result = {"headers": [], "types": {}, "aminoAcid": [], "nucleotide": [],
              "repeatedHeaders": repeated, "rows": len(table.rows),
              "withoutHeader": sum(1 for i, h in enumerate(table.headers)
                                   if not h and any(row[i] for row in table.rows))}
    if table.sheet is not None:
        result["sheet"] = table.sheet
        result["sheets"] = table.sheets
    for i, header in enumerate(table.headers):
        if not header or header in repeated:
            continue
        values = [row[i] for row in table.rows if row[i]]
        result["headers"].append(header)
        result["types"][header] = column_type(values)
        kind = sequence_kind(values)
        if kind is not None:
            result[kind].append(header)
    return result


def shown_id(m):
    return ("%s %s" % (m["plate"], m["name"])).strip()


def normalize_well(well):
    """A1, a01 and A01 are one well. The same rule as `normalizeWell` in the model."""
    m = re.fullmatch(r"([A-Za-z]+)0*([0-9]+)", well)
    return m.group(1).upper() + m.group(2) if m else well


def column_index(table, column):
    places = [i for i, h in enumerate(table.headers) if h == column]
    if not places:
        raise TableError('The table has no column "%s".' % column)
    if len(places) > 1:
        raise TableError('The table has %d columns named "%s".' % (len(places), column))
    return places[0]


def map_rows(table, mapping, amino_acid):
    """Each row as the mapping reads it, with what keeps it from being a whole clone.

    `issue` is the first that applies. `noId`, `noSequence` and `repeat` make no clone of
    their own, `conflict` stops the run, and `missing` and `unreadable` still make one.
    """
    identity = mapping["identity"]
    by_name = identity["kind"] == "name"
    id_at = column_index(table, identity["column" if by_name else "wellColumn"])
    plate_column = None if by_name else identity.get("plateColumn")
    plate_at = column_index(table, plate_column) if plate_column else None
    slots = [(s, column_index(table, mapping["sequences"][s])) for s in SLOTS[mapping["chains"]]]

    mapped, seen = [], {}
    for number, row in zip(table.numbers, table.rows):
        name = row[id_at] if by_name else normalize_well(row[id_at])
        plate = row[plate_at] if plate_at is not None else ""
        sequences, missing, unreadable = {}, [], []
        for slot, at in slots:
            sequence = clean_sequence(row[at])
            if not sequence:
                missing.append(slot)
            elif not is_readable(sequence, amino_acid):
                unreadable.append(slot)
            else:
                # An RNA sequence is read as its DNA: the steps after this know no U.
                sequences[slot] = sequence if amino_acid else sequence.replace("U", "T")

        issue = None
        if not name:
            issue = "noId"
        elif not sequences and not unreadable:
            issue = "noSequence"
        else:
            # Compared over every column, so only a verbatim copy counts as a repeat.
            first = seen.get((plate, name))
            if first is None:
                issue = "unreadable" if unreadable else "missing" if missing else None
            elif first["cells"] == row:
                issue = "repeat"
            else:
                issue = first["entry"]["issue"] = "conflict"
        entry = {"row": number, "plate": plate, "name": name, "sequences": sequences,
                 "missing": missing, "unreadable": unreadable, "issue": issue}
        if issue not in ("noId", "noSequence"):
            seen.setdefault((plate, name), {"cells": row, "entry": entry})
        mapped.append(entry)
    return mapped


def makes_clone(m):
    """Whether a row stands for a clone of its own: not set aside, not a repeat."""
    return m["issue"] not in SET_ASIDE


def absent_slots(mapped, slots):
    """The chains no row has. The run then reads the table as single chains and reports no
    chain as missing."""
    clones = [m for m in mapped if makes_clone(m)]
    return [slot for slot in slots if clones and all(slot in m["missing"] for m in clones)]


def check_rows(mapped, chains):
    """The numbers behind the dialog's alerts. Each problem lists the first rows with it."""
    def having(test):
        rows = [m["row"] for m in mapped if test(m)]
        return {"count": len(rows), "rows": rows[:MAX_EXAMPLES]}

    # A dict keeps the order of the file.
    conflicts = list({shown_id(m): None for m in mapped if m["issue"] == "conflict"})
    return {
        "rows": len(mapped),
        "clones": len({(m["plate"], m["name"]) for m in mapped if makes_clone(m)}),
        "conflictingIds": {"count": len(conflicts), "ids": conflicts[:MAX_EXAMPLES]},
        "noId": having(lambda m: m["issue"] == "noId"),
        "noSequence": having(lambda m: m["issue"] == "noSequence"),
        "repeats": having(lambda m: m["issue"] == "repeat"),
        "missing": {slot: having(lambda m, s=slot: makes_clone(m) and s in m["missing"])
                    for slot in ("heavy", "light")},
        "absent": absent_slots(mapped, SLOTS[chains]),
        "unreadable": having(lambda m: makes_clone(m) and m["unreadable"]),
    }


def preview_rows(table, mapped, properties):
    """One entry per row, for the Files page: lengths, not sequences. `values` holds the
    cells of the property columns, in their order."""
    places = [column_index(table, p["column"]) for p in properties]
    return [dict({k: m[k] for k in ("row", "plate", "name", "issue", "unreadable")},
                 lengths={slot: len(s) for slot, s in m["sequences"].items()},
                 values=[row[at] for at in places])
            for m, row in zip(mapped, table.rows)]


def clone_key(m, has_plate):
    """The key properties are stored under. The same rule as `propertyKey` in the model."""
    return m["plate"] + "\0" + m["name"] if has_plate else m["name"]


def table_genes(table, mapping):
    """Per slot and row, the genes of the mapped gene columns: {slot: [{"v": [...]}, ...]}."""
    genes = {}
    for slot, columns in (mapping.get("genes") or {}).items():
        places = [(g, column_index(table, columns[g])) for g in GENE_NAME if columns.get(g)]
        genes[slot] = [{g: gene_calls(row[at], g) for g, at in places} for row in table.rows]
    return genes


def build_sequences(mapped, mapping, amino_acid, label, genes):
    """The report's entries, and the FASTA records of the sequences: nucleotide, protein.

    An unreadable sequence stays in the report without a protein, so the run fails it
    where the scientist sees it. A clone with no plate column takes `label` as its plate,
    as a FASTA file of many records does.
    """
    has_plate = bool(mapping["identity"].get("plateColumn"))
    letters = "amino acids" if amino_acid else "nucleotides"
    sequences, reads, set_aside, nucleotides, frames = [], [], [], [], []
    for i, m in enumerate(mapped):
        plate = m["plate"] if has_plate else label
        source = {"plate": plate or NO_PLATE}
        if not makes_clone(m):
            set_aside.append(dict(source, path="Row %d" % m["row"], reason=SET_ASIDE[m["issue"]]))
            continue
        for slot in SLOTS[mapping["chains"]]:
            if slot in m["missing"]:
                continue
            seq_id = "s%05d" % len(sequences)
            path = "Row %d" % m["row"] if slot == "single" else "Row %d, %s" % (m["row"], slot)
            entry = {"id": seq_id, "plate": plate, "well": m["name"],
                     "chain": "" if slot == "single" else slot,
                     "pairKey": clone_key(m, has_plate), "extraReads": 0,
                     "source": "forward", "reads": [path], "qualityScale": "none"}
            if slot in genes:
                entry["genes"] = genes[slot][i]
            sequences.append(entry)
            sequence = m["sequences"].get(slot)
            if sequence is None:
                entry["reason"] = "Has letters that are not %s" % letters
                set_aside.append(dict(source, path=path, reason=entry["reason"]))
                continue
            entry["length"] = len(sequence)
            reads.append(dict(source, id=seq_id, path=path, length=len(sequence),
                              usableLength=len(sequence), qualitySource="none", kept=True))
            if amino_acid:
                frames.append(">%s|0\n%s\n" % (seq_id, sequence))
            else:
                nucleotides.append(">%s\n%s\n" % (seq_id, sequence))
                frames.extend(six_frames(seq_id, sequence))
    report = {"reads": reads, "setAside": set_aside, "sequences": sequences}
    return report, nucleotides, frames


def table_properties(table, mapped, mapping):
    """The mapped property columns in the shape of the sheet's: values by clone key."""
    has_plate = bool(mapping["identity"].get("plateColumn"))
    out = []
    for prop in mapping["properties"]:
        at = column_index(table, prop["column"])
        number = {"Long": LONG, "Double": DOUBLE}.get(prop["type"])
        values = {}
        for m, row in zip(mapped, table.rows):
            value = row[at]
            if not value or not makes_clone(m):
                continue
            if number:
                if value.upper() in NO_VALUE:
                    continue
                # The type was read from the file the columns were mapped on, and a
                # template or a script can bring another one.
                if not number.fullmatch(value):
                    raise TableError('The column "%s" was mapped as a number, but row %d holds '
                                     '"%s". Map the columns of this table again.'
                                     % (prop["column"], m["row"], value[:40]))
                value = value.lstrip("+")
            values[clone_key(m, has_plate)] = value
        out.append({"name": prop["column"], "type": prop["type"], "values": values})
    return out


def join_sheet(mapped, mapping, sheet):
    """The clones the properties sheet says nothing about, and the sheet's ids that no row
    has. Both empty without a sheet."""
    has_plate = bool(mapping["identity"].get("plateColumn"))
    if not sheet:
        return [], []
    measured = {key for prop in sheet for key in prop["values"]}
    clones = {clone_key(m, has_plate): shown_id(m) for m in mapped if makes_clone(m)}
    return ([name for key, name in clones.items() if key not in measured],
            sorted(" ".join(key.split("\0")).strip() for key in measured - clones.keys()))


def shortened(names):
    more = len(names) - MAX_LISTED
    return names[:MAX_LISTED] + ["and %d more" % more] if more > 0 else names


def write_json(name, value):
    pathlib.Path(name).write_text(json.dumps(value), encoding="utf-8")


def columns_main(path):
    try:
        result = describe_columns(load_table(path))
    except TableError as e:
        result = {"error": str(e)}
    write_json("columns.json", result)
    return 0


def check_main(path, request_path):
    """`request.json` holds the mapping, whether it is amino acid, and a `key` that names
    both and the file. The key goes back with the answer, so an answer to an earlier
    question is never taken for this one's."""
    request = json.loads(pathlib.Path(request_path).read_text(encoding="utf-8"))
    try:
        mapping = request["mapping"]
        result = check_rows(map_rows(load_table(path), mapping, request["aminoAcid"]),
                            mapping["chains"])
    except TableError as e:
        result = {"error": str(e)}
    write_json("check_result.json", dict(result, key=request["key"]))
    return 0


def preview_main(path, request_path):
    """The request of `--check`, with the property columns in the mapping. A table that
    cannot be read has no rows here: `--check` says why."""
    request = json.loads(pathlib.Path(request_path).read_text(encoding="utf-8"))
    try:
        table = load_table(path)
        mapped = map_rows(table, request["mapping"], request["aminoAcid"])
        mapping = request["mapping"]
        rows = preview_rows(table, mapped[:MAX_PREVIEW], mapping["properties"])
        total, absent = len(mapped), absent_slots(mapped, SLOTS[mapping["chains"]])
    except TableError:
        rows, total, absent = [], 0, []
    write_json("rows.json", {"key": request["key"], "rows": rows, "total": total,
                             "absent": absent})
    return 0


def read_main(path, request_path):
    """`request.json` holds the mapping, whether it is amino acid, the table's file name
    as `label`, and the properties of a separate sheet as `sheet`."""
    request = json.loads(pathlib.Path(request_path).read_text(encoding="utf-8"))
    mapping, amino_acid = request["mapping"], request["aminoAcid"]
    try:
        table = load_table(path)
        mapped = map_rows(table, mapping, amino_acid)
        found = check_rows(mapped, mapping["chains"])
        conflicts = found["conflictingIds"]
        if conflicts["count"]:
            more = conflicts["count"] - len(conflicts["ids"])
            raise TableError("The same ID is on rows that differ: %s%s. Each ID must name one clone."
                             % (", ".join(conflicts["ids"]), " and %d more" % more if more else ""))
        if not found["clones"]:
            raise TableError("No row has both an ID and a sequence.")
        properties = table_properties(table, mapped, mapping)
        genes = table_genes(table, mapping)
    except TableError as e:
        sys.exit("The table cannot be used. %s" % e)

    report, nucleotides, frames = build_sequences(mapped, mapping, amino_acid, request["label"],
                                                  genes)
    write_json("report.json", report)
    write_json("table_properties.json", properties)
    without, unused = join_sheet(mapped, mapping, request["sheet"])
    write_json("clones_without.json", shortened(without))
    write_json("values_without.json", shortened(unused))
    pathlib.Path("sequences.fasta").write_text("".join(nucleotides))
    pathlib.Path("frames.fasta").write_text("".join(frames))
    # A table carries no quality: no second peaks, and a reads table with no rows.
    write_json("peaks.json", {})
    pathlib.Path("reads.tsv").write_text("readKey\tplate\tmeanQuality\tusableLength\n")
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "--columns":
        return columns_main(argv[2])
    if len(argv) == 4 and argv[1] == "--check":
        return check_main(argv[2], argv[3])
    if len(argv) == 4 and argv[1] == "--preview":
        return preview_main(argv[2], argv[3])
    if len(argv) == 4 and argv[1] == "--read":
        return read_main(argv[2], argv[3])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
