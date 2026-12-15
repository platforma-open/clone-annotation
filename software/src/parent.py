"""Clone mutations against a declared lead, from mitool `repertoire analyze`.

Two jobs, one per step of the run:

- `prepare` (run before mitool) writes the reads mitool aligns and the parents it
  aligns them to. Every consensus record goes in as one read, in file order, so a
  read's index in mitool's `--read-assignments` table is its line here.
- The join (imported by annotate.py) reads mitool's tables back and gives every
  read, then every clone, its call against the lead.

The quality written for each read is a constant: the run switches every mitool
quality gate off and leaves quality to the block's own QC.

Usage: parent.py prepare --sequences nucleotide.fasta --leads leads.json
           --out_reads reads.fastq --out_ids read_ids.txt --out_parents parents.fa
"""

import argparse
import csv
import json
import pathlib
import re
import sys

# A lead names up to three parents. Each one's id is the lead name and the part.
PARENT_SEP = "|"
LEAD_PARTS = (("vh", "VH"), ("vl", "VL"), ("scfv", "scFv"))
CONSTANT_QUALITY = "I"

IN_VARIANT = "InVariant"

# The clone-level status of a parent call.
AGREED = "Agreed"
WELLS_DISAGREE = "Wells disagree"
SOME_NOT_ALIGNED = "Some wells not aligned"
NOT_ALIGNED = "Not aligned"
LEADS_DISAGREE = "Chains match different references"

# The Regions value of a chain whose domain a reference gave: ANARCI found none,
# or stopped before FR4.
FROM_REFERENCE = "From reference"
# Regions ANARCI numbers before it reaches the place it stops on a long insert.
KEPT_REGIONS = ("FR1", "CDR1", "FR2", "CDR2", "FR3")
# The chain class a single-chain reference part stands for. An scFv part is both
# chains in one sequence, so it cannot stand in for one.
PART_CHAIN = {"VH": "H", "VL": "KL"}

_NOT_BASES = re.compile(r"[^ACGTN]")


def clean_sequence(seq):
    """Upper case, with whitespace and digits (a pasted GenBank block) removed."""
    seq = re.sub(r"[\s\d]", "", seq or "").upper()
    if _NOT_BASES.search(seq):
        raise ValueError("Not a nucleotide sequence: %r" % seq[:40])
    return seq


def parents_from_leads(leads):
    """Every (parentId, lead name, part, sequence) the leads declare, in order."""
    out = []
    for lead in leads:
        name = (lead.get("name") or "").strip()
        for field, part in LEAD_PARTS:
            seq = clean_sequence(lead.get(field))
            if name and seq:
                out.append((name + PARENT_SEP + part, name, part, seq))
    return out


def parent_sequences(leads):
    """parentId -> nucleotide sequence, for every part the leads declare."""
    return {pid: seq for pid, _name, _part, seq in parents_from_leads(leads)}


def lead_of(parent_id):
    return parent_id.rsplit(PARENT_SEP, 1)[0] if parent_id else ""


def read_fasta_records(path):
    """(id, sequence) in file order. The id is the header's first token."""
    records, rid, chunks = [], None, []
    for line in pathlib.Path(path).read_text().splitlines():
        if line.startswith(">"):
            if rid is not None:
                records.append((rid, "".join(chunks)))
            rid, chunks = (line[1:].split() or [""])[0], []
        elif rid is not None:
            chunks.append(line.strip())
    if rid is not None:
        records.append((rid, "".join(chunks)))
    return records


def prepare(sequences, leads_path, out_reads, out_ids, out_parents):
    parents = parents_from_leads(json.loads(pathlib.Path(leads_path).read_text()))
    if not parents:
        raise ValueError("No lead carries a sequence")
    with open(out_parents, "w") as handle:
        for parent_id, _name, _part, seq in parents:
            handle.write(">%s\n%s\n" % (parent_id, seq))
    with open(out_reads, "w") as reads, open(out_ids, "w") as ids:
        for index, (rid, seq) in enumerate(read_fasta_records(sequences)):
            # mitool rejects an empty record; a placeholder base keeps the index aligned.
            seq = seq.upper() or "N"
            reads.write("@%d\n%s\n+\n%s\n" % (index, seq, CONSTANT_QUALITY * len(seq)))
            ids.write(rid + "\n")


def _read_tsv(path):
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _count(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _regions(row, prefix):
    """mitool's per-region columns (`nSeqFR1`, `aaSeqCDR3`, ...) by region name."""
    return {k[len(prefix):]: v for k, v in row.items() if k.startswith(prefix)}


def read_calls(assignments, read_ids, variants, aa_variants):
    """Each read id's call against its parent.

    A call is `{"status", "parentId", "lead", "variantKey", "aaVariantKey",
    "ntMutations", "ntMutationCount", "aaMutations", "aaMutationCount",
    "ntSequence", "aaSequence", "frameShift", "regionsNt", "regionsAa"}`, the
    sequences being the read's span over its parent, and the regions its pieces over
    the reference's regions, by region name. Only `status` is set for a read that went
    into no variant.
    """
    ids = pathlib.Path(read_ids).read_text().splitlines()
    nt = {(r["parentId"], r["variantKey"]): r for r in _read_tsv(variants)}
    aa = {(r["parentId"], r["aaVariantKey"]): r for r in _read_tsv(aa_variants)}
    calls = {}
    for row in _read_tsv(assignments):
        index = int(row["readIndex"])
        if index >= len(ids):
            raise ValueError("Read index %d is past the %d reads written" % (index, len(ids)))
        call = {"status": row["status"]}
        if row["status"] == IN_VARIANT:
            variant = nt[(row["parentId"], row["variantKey"])]
            call.update({
                "parentId": row["parentId"],
                "lead": lead_of(row["parentId"]),
                "variantKey": row["variantKey"],
                "ntMutations": variant.get("mutations", ""),
                "ntMutationCount": _count(variant.get("mutationCount")),
                "aaVariantKey": row.get("aaVariantKey", ""),
                "ntSequence": variant.get("ntSequence", ""),
                "frameShift": variant.get("frameShift", "").lower() == "true",
                "regionsNt": _regions(variant, "nSeq"),
            })
            protein = aa.get((row["parentId"], call["aaVariantKey"]))
            if protein is not None:
                call["aaMutations"] = protein.get("mutations", "")
                call["aaMutationCount"] = _count(protein.get("mutationCount"))
                call["aaSequence"] = protein.get("aaSequence", "")
                call["regionsAa"] = _regions(protein, "aaSeq")
        calls[ids[index]] = call
    if len(calls) != len(ids):
        raise ValueError("mitool reported %d of %d reads" % (len(calls), len(ids)))
    return calls


def fill_from_reference(entry, features, whole, numbered):
    """Give a chain whose domain ANARCI could not number in full its domain from its
    reference call.

    Two cases: ANARCI found no domain, or it numbered one (status `numbered`) but
    stopped before FR4, as it does on a long CDR insert. Either way the read must
    have gone into a variant of a VH or VL reference, on the same side ANARCI saw,
    if it saw one. Since mitool only calls a read that covers its whole reference,
    the read's span over the reference is the domain. When the reference has region
    borders, mitool cut the read along them and every region comes from that, the
    domain being FR1 to FR4. Without borders the domain is the whole span (the
    `whole` region, and so the clone key); FR1 to FR3 are kept where ANARCI numbered
    them, and CDR3 and FR4 are left empty. A domain that shifts the frame or holds a
    stop is not productive. Returns whether the chain was filled.
    """
    call = entry.get("parent")
    if not call or call.get("status") != IN_VARIANT or not call.get("ntSequence"):
        return False
    chain = PART_CHAIN.get(call["parentId"].rsplit(PARENT_SEP, 1)[-1])
    if chain is None:
        return False
    observed = entry.get("observedChain")
    if observed:
        if entry.get("status") != numbered or entry.get("domainComplete") or observed != chain:
            return False
    regions = [f for f in features if f != whole]
    by_ref_nt = call.get("regionsNt") or {}
    by_ref_aa = call.get("regionsAa") or {}
    # Lengths and viewer tracks laid on the numbered domain no longer line up with it.
    for cut in ("cdr3LenAa", "cdr3LenNt", "segmentsNt", "germlineNt", "germlineAa"):
        entry.pop(cut, None)
    if all(by_ref_nt.get(r) for r in regions):
        nt = {r: by_ref_nt[r] for r in regions}
        aa = {r: by_ref_aa.get(r, "") for r in regions}
        nt[whole] = "".join(nt[r] for r in regions)
        aa[whole] = ("".join(aa[r] for r in regions) if all(aa.values())
                     else call.get("aaSequence", ""))
        if aa["CDR3"]:
            entry["cdr3LenAa"] = len(aa["CDR3"])
        entry["cdr3LenNt"] = len(nt["CDR3"])
    else:
        keep = set(KEPT_REGIONS) if observed else set()
        nt = {f: (entry.get("nt") or {}).get(f, "") if f in keep else "" for f in features}
        aa = {f: (entry.get("aa") or {}).get(f, "") if f in keep else "" for f in features}
        nt[whole] = call["ntSequence"]
        aa[whole] = call.get("aaSequence", "")
    stop = call.get("frameShift") or "*" in aa[whole] or not aa[whole]
    entry.update({
        "observedChain": chain,
        "nt": nt,
        "aa": aa,
        "status": FROM_REFERENCE,
        "regionStatus": FROM_REFERENCE,
        "domainComplete": True,
        "stopRegion": whole if stop else "",
        "productive": "no" if stop else "yes",
        "productiveFlag": "false" if stop else "true",
    })
    return True


def clone_call(entries):
    """One clone side's call, from the entries of its wells.

    The call most aligned wells share wins; the status says when wells disagree
    or some did not align. Entries carry their read's call under "parent".
    """
    calls = [e.get("parent") for e in entries if e is not None]
    aligned = [c for c in calls if c and c.get("status") == IN_VARIANT]
    if not aligned:
        return {"status": NOT_ALIGNED} if calls else None
    tally = {}
    for c in aligned:
        tally.setdefault((c["parentId"], c["variantKey"]), []).append(c)
    best = max(tally.values(), key=len)
    status = AGREED
    if len(tally) > 1:
        status = WELLS_DISAGREE
    elif len(aligned) < len(calls):
        status = SOME_NOT_ALIGNED
    return dict(best[0], status=status)


def lead_conflict(heavy, light):
    """Both chains called, against two different leads."""
    return bool(heavy and light and heavy.get("lead") and light.get("lead")
                and heavy["lead"] != light["lead"])


SIDE_FIELDS = ["lead", "parentId", "ntMutations", "ntMutationCount", "aaMutations",
               "aaMutationCount", "status"]


def _sub_names(subregions, side):
    return [s["name"] for s in subregions or () if s["side"] == side]


def side_columns(subregions=()):
    """The parent columns, heavy then light: the call, then each named sub-region of
    that side's references, nt and aa (`heavy_sub_Graft_nt`)."""
    cols = []
    for side in ("heavy", "light"):
        cols += ["%s_parent_%s" % (side, f) for f in SIDE_FIELDS]
        for name in _sub_names(subregions, side):
            cols += ["%s_sub_%s_nt" % (side, name), "%s_sub_%s_aa" % (side, name)]
    return cols


def side_cells(call, names=()):
    if call is None:
        return [""] * (len(SIDE_FIELDS) + 2 * len(names))
    cells = ["" if call.get(f) is None else call.get(f) for f in SIDE_FIELDS]
    for name in names:
        cells += [(call.get("regionsNt") or {}).get(name, ""),
                  (call.get("regionsAa") or {}).get(name, "")]
    return cells


def clone_cells(members, subregions=()):
    """The parent columns of one clone row: heavy then light."""
    heavy = clone_call([m["heavy"] for m in members if m.get("heavy")])
    light = clone_call([m["light"] for m in members if m.get("light")])
    if lead_conflict(heavy, light):
        heavy = dict(heavy, status=LEADS_DISAGREE)
        light = dict(light, status=LEADS_DISAGREE)
    cells = (side_cells(heavy, _sub_names(subregions, "heavy"))
             + side_cells(light, _sub_names(subregions, "light")))
    return cells, (heavy, light)


def write_state_matrix(path, rows, state_matrix):
    """The aa state matrix keyed by clone: `[clone key, parentId, position] -> state`.

    `rows` is `(clone key, heavy call, light call)`. A clone takes the rows of each
    chain's aa variant; an scFv's two chains share one construct variant, which is
    written once.
    """
    wanted = {}
    for key, heavy, light in rows:
        for call in (heavy, light):
            if call and call.get("aaVariantKey"):
                wanted.setdefault((call["parentId"], call["aaVariantKey"]), set()).add(key)
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["variantKey", "parentId", "position", "state"])
        for r in _read_tsv(state_matrix):
            for key in sorted(wanted.get((r["parentId"], r["variantKey"]), ())):
                writer.writerow([key, r["parentId"], r["position"], r["state"]])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--sequences", required=True)
    prep.add_argument("--leads", required=True)
    prep.add_argument("--out_reads", required=True)
    prep.add_argument("--out_ids", required=True)
    prep.add_argument("--out_parents", required=True)
    frames = sub.add_parser("reference-frames", help="The references' six frames, for ANARCI")
    frames.add_argument("--leads", required=True)
    frames.add_argument("--out_frames", required=True)
    frames.add_argument("--out_ids", required=True)
    regs = sub.add_parser("regions", help="The references' region borders and the mitool overlay")
    regs.add_argument("--leads", required=True)
    regs.add_argument("--mode", choices=["auto", "manual"], required=True)
    regs.add_argument("--scheme", default="imgt")
    regs.add_argument("--ids", help="reference-frames' id map (auto)")
    regs.add_argument("--csv_h")
    regs.add_argument("--csv_kl")
    regs.add_argument("--out_report", help="Borders or the error, by parent id")
    regs.add_argument("--out_overlay")
    regs.add_argument("--out_subregions")
    regs.add_argument("--strict", action="store_true",
                      help="Stop when a reference cannot be numbered to FR4")
    args = p.parse_args(argv)
    if args.command == "prepare":
        prepare(args.sequences, args.leads, args.out_reads, args.out_ids, args.out_parents)
    elif args.command == "reference-frames":
        import refregions
        refregions.write_frames(json.loads(pathlib.Path(args.leads).read_text()),
                                args.out_frames, args.out_ids)
    elif args.command == "regions":
        return regions_command(args)
    return 0


def regions_command(args):
    import refregions
    leads = json.loads(pathlib.Path(args.leads).read_text())
    if args.mode == "auto":
        borders = refregions.number_all(leads, args.ids, {"H": args.csv_h, "KL": args.csv_kl},
                                        args.scheme)
    else:
        borders = refregions.manual_borders(leads)
    if args.out_report:
        pathlib.Path(args.out_report).write_text(json.dumps(borders))
    failed = {pid: b["error"] for pid, b in borders.items() if "error" in b}
    if failed and args.strict:
        names = "; ".join("%s %s: %s" % (*pid.rsplit(PARENT_SEP, 1), e) for pid, e in failed.items())
        sys.stderr.write(
            "Cannot find the regions of %s. Switch off \"Auto-detect regions\" in Settings and "
            "set the regions of this reference by hand.\n" % names)
        return 1
    usable = {pid: b for pid, b in borders.items() if "error" not in b}
    if args.out_overlay:
        pathlib.Path(args.out_overlay).write_text(json.dumps(refregions.overlay(usable)))
    if args.out_subregions:
        pathlib.Path(args.out_subregions).write_text(json.dumps(refregions.subregions(usable)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
