"""Region borders of the references, and the mitool overlay built from them.

A reference part (VH, VL or scFv) gets its FR/CDR borders one of two ways:

- auto: ANARCI numbers the part, as it numbers every read. A VH or VL part is one
  domain; an scFv part is two, with the linker the gap between them.
- manual: the user's region table, carried in the part's `regions` rows.

Either way the borders become mitool's `--parent-regions` overlay, in the parent's
own nucleotide coordinates, so mitool can slice every variant by them.
"""

import json
import pathlib

import parent
from annotate import COMPLEMENT, SIDES, codon_reader, pick_frame, read_anarci, scfv_split, translate
from regions import BUCKET_TABLE, BUCKETS, REGION_RANGES, REGIONS, build_regions

LINKER = "Linker"
# Bases of a part outside its domain(s). They are regions like any other, so the rows
# always add up to the part, and so are reads: a read must cover them too.
UPSTREAM = "Upstream"
DOWNSTREAM = "Downstream"
SIDE_PREFIX = {"heavy": "H_", "light": "L_"}
PART_SIDE = {"VH": "heavy", "VL": "light"}
PART_FIELD = {part: field for field, part in parent.LEAD_PARTS}
MIN_PROTEIN = 20


def parts(leads):
    """Every reference part: (parentId, part, sequence, its manual rows or None)."""
    by_name = {(lead.get("name") or "").strip(): lead for lead in leads}
    out = []
    for parent_id, name, part, seq in parent.parents_from_leads(leads):
        rows = ((by_name[name].get("regions") or {}).get(PART_FIELD[part]))
        out.append((parent_id, part, seq, rows))
    return out


def write_frames(leads, out_frames, out_ids):
    """Six protein frames per part, for ANARCI, under a short id (`r<i>`): a parent id
    holds the `|` that frame ids already use."""
    ids = {}
    with open(out_frames, "w") as handle:
        for i, (parent_id, _part, seq, _rows) in enumerate(parts(leads)):
            rid = "r%d" % i
            ids[rid] = parent_id
            reverse = seq.translate(COMPLEMENT)[::-1]
            for frame in range(6):
                protein = translate((seq if frame < 3 else reverse)[frame % 3:])
                if len(protein) >= MIN_PROTEIN:
                    handle.write(">%s|%d\n%s\n" % (rid, frame, protein))
    pathlib.Path(out_ids).write_text(json.dumps(ids))


def _domain(pick, seq, scheme):
    """One numbered domain: (side, nt start in the part, region lengths, error). A
    domain cut short still returns the lengths ANARCI did number, for a first guess."""
    bucket, frame, numbering, _score = pick
    if frame >= 3:
        return None, 0, None, "reads in reverse; paste it in coding orientation"
    labels, residues, _s, start, _chain = numbering
    amino, bases = build_regions(labels, residues, REGION_RANGES[scheme][BUCKET_TABLE[bucket]],
                                 codon_reader(seq, frame), start)
    side = SIDES.get(bucket)
    lengths = [len(bases[r]) for r in REGIONS]
    if not (amino.get("CDR3") and amino.get("FR4")):
        last = [r for r in REGIONS if amino.get(r)]
        return side, frame % 3 + 3 * start, lengths, (
            "ANARCI numbered it only to %s, as it does on a long CDR insert"
            % (last[-1] if last else "nothing"))
    return side, frame % 3 + 3 * start, lengths, None


# A whole FR4 in nucleotides: 11 residues on a heavy chain (WGQGTLVTVSS), 10 on a light.
FR4_NT = {"heavy": 33, "light": 30}


def _rows(domains, part, seq):
    """Table rows from numbered domains: Upstream, the regions (and the Linker), Downstream."""
    rows, at = [{"name": UPSTREAM, "length": domains[0][1]}], domains[0][1]
    for i, (side, begin, lengths) in enumerate(domains):
        if i > 0:
            rows.append({"name": LINKER, "length": begin - at})
            at = begin
        prefix = SIDE_PREFIX[side] if part == "scFv" else ""
        for region, length in zip(REGIONS, lengths):
            rows.append({"name": prefix + region, "length": length})
            at += length
    rows.append({"name": DOWNSTREAM, "length": len(seq) - at})
    return rows


def _guess(side, begin, lengths, seq):
    """Rows for a domain ANARCI cut short: FR1 to FR3 as numbered, then CDR3 and a
    whole FR4 out of what is left. A first guess for the user to correct."""
    kept = lengths[:5]
    rest = len(seq) - begin - sum(kept)
    fr4 = min(FR4_NT.get(side, 33), max(rest - 3, 0))
    return _rows([(side, begin, kept + [rest - fr4, fr4])], "", seq)

def number_part(rid, part, seq, by_bucket, scheme):
    """A part's borders from ANARCI: `{"regions": [{name, length}]}`, rows that add up
    to the part, or `{"error": reason}`. A single domain cut short also gets guessed `regions`, so the
    region table can start from them."""
    if part == "scFv":
        picks = scfv_split(rid, by_bucket, scheme)
        if len(picks) != 2:
            return {"error": "ANARCI did not find a heavy and a light domain in it"}
    else:
        best = pick_frame(rid, by_bucket)
        if best is None:
            return {"error": "ANARCI found no variable domain in it"}
        picks = [best]

    domains = []
    for pick in picks:
        side, begin, lengths, error = _domain(pick, seq, scheme)
        if part != "scFv" and side is not None and side != PART_SIDE[part]:
            return {"error": "it reads as a %s chain" % side}
        if error:
            if part != "scFv" and lengths is not None:
                return {"error": error, "regions": _guess(side, begin, lengths, seq)}
            return {"error": error}
        domains.append((side, begin, lengths))
    return {"regions": _rows(domains, part, seq)}


def number_all(leads, ids_path, csv_paths, scheme):
    """Every part's ANARCI borders, by parent id."""
    ids = json.loads(pathlib.Path(ids_path).read_text())
    rid_of = {pid: rid for rid, pid in ids.items()}
    by_bucket = {b: read_anarci(csv_paths.get(b)) for b in BUCKETS}
    return {pid: number_part(rid_of[pid], part, seq, by_bucket, scheme)
            for pid, part, seq, _rows in parts(leads)}


def _spans(rows, start):
    """Rows of {name, length, children?} as overlay regions from `start`."""
    out, at = [], start
    for row in rows:
        span = {"name": row["name"], "begin": at, "end": at + int(row["length"])}
        children, inner = [], at
        for child in row.get("children") or []:
            children.append({"name": child["name"], "begin": inner, "end": inner + int(child["length"])})
            inner += int(child["length"])
        if children:
            span["children"] = children
        out.append(span)
        at = span["end"]
    return out


def _bare(name):
    """A row's region name without the side prefix an scFv part gives it."""
    for prefix in SIDE_PREFIX.values():
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def imputed_names(rows, imputed):
    """The rows to mark imputed, by name.

    A domain row is one whose region the assembling feature leaves out. The bases
    outside the domains go with the flank next to them: a read that stops inside FR1
    never reaches what lies before FR1 either, so leaving Upstream required would keep
    the read rejected for the very gap imputation is meant to cover.
    """
    if not imputed:
        return set()
    wanted = set(imputed)
    inner = [r["name"] for r in rows if r["name"] not in (UPSTREAM, DOWNSTREAM, LINKER)]
    out = {name for name in inner if _bare(name) in wanted}
    if inner and inner[0] in out:
        out.add(UPSTREAM)
    if inner and inner[-1] in out:
        out.add(DOWNSTREAM)
    return out


def overlay(borders, imputed=()):
    """mitool's `--parent-regions` overlay from `{parentId: {"regions"}}`, rows that
    cover the part from its first base. Empty rows are left out, but still advance
    nothing: mitool refuses an empty span.

    A row named in `imputed` is marked so. mitool then drops it from the span a read
    has to cover and fills it from the parent, in lower case.
    """
    parents = {}
    for pid, b in borders.items():
        rows = [r for r in b["regions"] if int(r["length"]) > 0]
        fill = imputed_names(rows, imputed)
        spans = _spans(rows, 0)
        for span in spans:
            if span["name"] in fill:
                span["imputed"] = True
        parents[pid] = {"scheme": "vdj", "regions": spans}
    return {"version": 1, "parents": parents}


def subregions(borders):
    """The named sub-regions, as `{"side", "name"}` in first-seen order. A VH or VL
    part's are on its chain's side; an scFv part's on the side of the row they divide."""
    out, seen = [], set()
    for pid, b in borders.items():
        part = pid.rsplit(parent.PARENT_SEP, 1)[-1]
        for row in b["regions"]:
            side = PART_SIDE.get(part)
            if part == "scFv":
                side = next((s for s, p in SIDE_PREFIX.items() if row["name"].startswith(p)), None)
            for child in row.get("children") or []:
                if side and (side, child["name"]) not in seen:
                    seen.add((side, child["name"]))
                    out.append({"side": side, "name": child["name"]})
    return out


def manual_borders(leads):
    """The user's region tables, by parent id. Rows cover the whole part."""
    return {pid: {"regions": rows} for pid, _part, _seq, rows in parts(leads) if rows}
