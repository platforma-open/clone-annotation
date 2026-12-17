"""AIRR Rearrangement rows from the block's own annotation.

Standard library only. `annotate.py` gathers what each row needs and calls `write`.

Coordinates follow the AIRR convention: 1-based, both ends included, counted on the strand
the domain was numbered on. Where that strand is the reverse complement of the consensus,
`rev_comp` is T and `sequence` stays the consensus as it was read.
"""

import csv
import re
from typing import Dict, Iterable, List, Optional, Tuple

REGION_FIELDS = [("FR1", "fwr1"), ("CDR1", "cdr1"), ("FR2", "fwr2"), ("CDR2", "cdr2"),
                 ("FR3", "fwr3"), ("CDR3", "cdr3"), ("FR4", "fwr4")]

GENES = ["v", "d", "j"]

COLUMNS = (
    ["sequence_id", "sequence", "sequence_aa", "rev_comp", "productive", "locus",
     "v_call", "d_call", "j_call", "c_call",
     "sequence_alignment", "germline_alignment",
     "sequence_alignment_aa", "germline_alignment_aa",
     "junction", "junction_aa", "junction_length", "junction_aa_length",
     "v_cigar", "d_cigar", "j_cigar"]
    + ["%s_%s" % (g, f) for g in GENES
       for f in ("sequence_start", "sequence_end", "germline_start", "germline_end")]
    + ["v_identity", "j_identity"]
    + [name for _, name in REGION_FIELDS]
    + ["%s_aa" % name for _, name in REGION_FIELDS]
    + ["%s_%s" % (name, end) for _, name in REGION_FIELDS for end in ("start", "end")]
    + ["cell_id"]
    # Not AIRR fields. The spec allows extra columns, and readers skip the ones they
    # do not know.
    + ["wells", "well_count", "mean_quality"]
)

# Every field name of the AIRR Rearrangement schema (airr 2.0.0). The spec lets a file add
# columns only under names it does not define, so a sheet property may not take one of these.
AIRR_FIELDS = frozenset(
    """
    sequence_id sequence quality sequence_aa rev_comp productive vj_in_frame stop_codon
    complete_vdj locus locus_species v_call d_call d2_call j_call c_call
    sequence_alignment quality_alignment sequence_alignment_aa germline_alignment
    germline_alignment_aa junction junction_aa np1 np1_aa np2 np2_aa np3 np3_aa cdr1
    cdr1_aa cdr2 cdr2_aa cdr3 cdr3_aa fwr1 fwr1_aa fwr2 fwr2_aa fwr3 fwr3_aa fwr4 fwr4_aa
    v_score v_identity v_support v_cigar d_score d_identity d_support d_cigar d2_score
    d2_identity d2_support d2_cigar j_score j_identity j_support j_cigar c_score
    c_identity c_support c_cigar v_sequence_start v_sequence_end v_germline_start
    v_germline_end v_alignment_start v_alignment_end d_sequence_start d_sequence_end
    d_germline_start d_germline_end d_alignment_start d_alignment_end d2_sequence_start
    d2_sequence_end d2_germline_start d2_germline_end d2_alignment_start d2_alignment_end
    j_sequence_start j_sequence_end j_germline_start j_germline_end j_alignment_start
    j_alignment_end c_sequence_start c_sequence_end c_germline_start c_germline_end
    c_alignment_start c_alignment_end cdr1_start cdr1_end cdr2_start cdr2_end cdr3_start
    cdr3_end fwr1_start fwr1_end fwr2_start fwr2_end fwr3_start fwr3_end fwr4_start
    fwr4_end v_sequence_alignment v_sequence_alignment_aa d_sequence_alignment
    d_sequence_alignment_aa d2_sequence_alignment d2_sequence_alignment_aa
    j_sequence_alignment j_sequence_alignment_aa c_sequence_alignment
    c_sequence_alignment_aa v_germline_alignment v_germline_alignment_aa
    d_germline_alignment d_germline_alignment_aa d2_germline_alignment
    d2_germline_alignment_aa j_germline_alignment j_germline_alignment_aa
    c_germline_alignment c_germline_alignment_aa junction_length junction_aa_length
    np1_length np2_length np3_length n1_length n2_length n3_length p3v_length p5d_length
    p3d_length p5d2_length p3d2_length p5j_length v_frameshift j_frameshift d_frame
    d2_frame consensus_count duplicate_count umi_count cell_id clone_id repertoire_id
    reactivity_id reactivity_ref sample_processing_id data_processing_id
    rearrangement_type rearrangement_id rearrangement_set_id germline_database
    """.split()
)

LOCI = {"IGH", "IGK", "IGL", "TRA", "TRB", "TRG", "TRD"}

# Loci that recombine without a D gene. MiXCR can still place a few bases of a heavy-chain
# D inside a light chain's junction by chance; such a call is dropped rather than exported.
NO_D_LOCI = {"IGK", "IGL", "TRA", "TRG"}

# The block marks a germline position no gene templates with "."; AIRR germlines carry N.
GERMLINE_GAP = "."
ALIGNMENT_GAP = "-"


def flag(value) -> str:
    return {"yes": "T", "no": "F", True: "T", False: "F"}.get(value, "")


def gene_alignment(alignment, germline_size: Optional[int], read_offset: int,
                   query_length: int) -> Optional[Dict[str, object]]:
    """One gene's CIGAR, its span on the query and on the germline, and its identity.

    `alignment` is `(germlineFrom, germlineTo, readFrom, readTo, mutations)` as
    `annotate.parse_alignment` gives it, 0-based and end-exclusive, with mutations in
    germline coordinates. `read_offset` is where the read MiXCR aligned sits on the query.
    None when the mutations do not walk from one end of the alignment to the other, which
    a malformed alignment string would cause.
    """
    g0, g1, r0, r1, muts = alignment
    subs, dels, ins = set(), set(), {}
    for kind, pos, _germ, _read in muts:
        if kind == "S":
            subs.add(pos)
        elif kind == "D":
            dels.add(pos)
        elif kind == "I":
            ins[pos] = ins.get(pos, 0) + 1

    ops: List[str] = []
    matches = 0
    g, r = g0, r0
    while g < g1:
        if ins.get(g, 0) > 0:
            ins[g] -= 1
            ops.append("I")
            r += 1
        elif g in dels:
            ops.append("D")
            g += 1
        else:
            ops.append("M")
            matches += g not in subs
            g += 1
            r += 1
    if r != r1 or not ops:
        return None

    lead_s = read_offset + r0
    trail_s = query_length - (read_offset + r1)
    trail_n = germline_size - g1 if germline_size is not None else 0
    if trail_s < 0 or trail_n < 0:
        return None
    parts = []
    if lead_s:
        parts.append("%dS" % lead_s)
    if g0:
        parts.append("%dN" % g0)
    parts.append(_compress(ops))
    if trail_s:
        parts.append("%dS" % trail_s)
    if trail_n:
        parts.append("%dN" % trail_n)
    return {
        "cigar": "".join(parts),
        "sequence_start": read_offset + r0 + 1,
        "sequence_end": read_offset + r1,
        "germline_start": g0 + 1,
        "germline_end": g1,
        "identity": round(matches / len(ops), 4),
    }


def aligned_pair(strand: str, domain_offset: int, domain_length: int, read_offset: int,
                 alignments: List[tuple]) -> Optional[Tuple[str, str]]:
    """`sequence_alignment` and `germline_alignment` over the domain, column by column.

    A germline base the read lacks is a `-` column in the sequence, a read base no germline
    templates is a `-` column in the germline, and a base no gene covers (the junction's
    added bases) is N in the germline. The deleted bases come from the alignment's own `D`
    mutations, which carry the germline base. `alignments` are parsed as in
    `gene_alignment`, read coordinates offset by `read_offset` on `strand`. None when no
    alignment walks cleanly.
    """
    germline: Dict[int, str] = {}
    deleted: Dict[int, List[str]] = {}
    for g0, g1, r0, r1, muts in alignments:
        subs, dels, ins = {}, {}, {}
        for kind, pos, germ, _read in muts:
            if kind == "S":
                subs[pos] = germ
            elif kind == "D":
                dels[pos] = germ
            elif kind == "I":
                ins[pos] = ins.get(pos, 0) + 1
        g, r = g0, r0
        columns: Dict[int, str] = {}
        gaps: Dict[int, List[str]] = {}
        while g < g1:
            q = read_offset + r
            if ins.get(g, 0) > 0:
                ins[g] -= 1
                columns[q] = ALIGNMENT_GAP
                r += 1
            elif g in dels:
                gaps.setdefault(q, []).append(dels[g] or "N")
                g += 1
            else:
                if not 0 <= q < len(strand):
                    break
                columns[q] = subs.get(g) or strand[q]
                g += 1
                r += 1
        if r != r1:
            continue
        germline.update(columns)
        deleted.update(gaps)
    if not germline:
        return None
    sequence_out, germline_out = [], []
    for q in range(domain_offset, domain_offset + domain_length):
        if q != domain_offset:
            for base in deleted.get(q, []):
                sequence_out.append(ALIGNMENT_GAP)
                germline_out.append(base)
        sequence_out.append(strand[q])
        germline_out.append(germline.get(q, "N"))
    return "".join(sequence_out), "".join(germline_out)


def _compress(ops: List[str]) -> str:
    out, run, last = [], 0, None
    for op in ops + [None]:
        if op == last:
            run += 1
            continue
        if last is not None:
            out.append("%d%s" % (run, last))
        last, run = op, 1
    return "".join(out)


def region_spans(bases: Dict[str, str], domain_offset: int) -> Dict[str, Tuple[int, int]]:
    """Each region's span on the query. The regions are consecutive codons of the domain,
    in order, so each starts where the one before it ends."""
    spans = {}
    at = domain_offset
    for region, name in REGION_FIELDS:
        length = len(bases.get(region, ""))
        if length:
            spans[name] = (at + 1, at + length)
        at += length
    return spans


def gene_call(record: Dict[str, object], gene: str) -> str:
    """The best hit, or every gene a table names. There a name without an allele is left out
    only where an allele of the same gene is named too."""
    names = (record.get("tableGenes") or {}).get(gene)
    if not names:
        return record.get("%sHit" % gene, "")
    with_allele = {n.split("*")[0] for n in names if "*" in n}
    return ", ".join(n for n in names if n not in with_allele)


def row(record: Dict[str, object]) -> Dict[str, object]:
    """One AIRR row from the record `annotate.py` builds per sequence.

    The record carries `id`, `nucleotide` (the consensus as read, "" for an amino-acid
    set), `strand` (the strand the domain was numbered on), `revComp`, the entry's
    `nt`/`aa` regions and gene calls, `junctionNt`/`junctionAa`, `germlineAa`, `read` (what MiXCR aligned) and `alignments` (gene letter to
    `(parsed alignment, germline size)`), plus the identity fields. `lightSide` marks the
    light chain of a pair, which has no D even when its locus is unresolved.
    """
    nt = record.get("nt") or {}
    aa = record.get("aa") or {}
    no_d = record.get("lightSide") or record.get("locus") in NO_D_LOCI
    strand = record.get("strand") or ""
    domain = nt.get("VDJRegion", "")
    out: Dict[str, object] = {c: "" for c in COLUMNS}
    out.update({
        "sequence_id": record["id"],
        "sequence": record.get("nucleotide") or "",
        "sequence_aa": "" if record.get("nucleotide") else aa.get("VDJRegion", ""),
        "rev_comp": flag(bool(record.get("revComp"))) if record.get("nucleotide") else "",
        "productive": flag(record.get("productive")),
        # A light chain neither tool could call kappa or lambda has no single locus.
        "locus": record.get("locus", "") if record.get("locus") in LOCI else "",
        "v_call": gene_call(record, "v"),
        "d_call": "" if no_d else record.get("dHit", ""),
        "j_call": gene_call(record, "j"),
        "c_call": record.get("cHit", ""),
        "sequence_alignment": domain,
        "sequence_alignment_aa": aa.get("VDJRegion", ""),
        "junction": record.get("junctionNt", ""),
        "junction_aa": record.get("junctionAa", ""),
        "cell_id": record.get("cellId", ""),
        "wells": record.get("wells", ""),
        "well_count": record.get("wellCount", ""),
        "mean_quality": record.get("meanQuality", ""),
    })
    if out["junction"]:
        out["junction_length"] = len(out["junction"])
    if out["junction_aa"]:
        out["junction_aa_length"] = len(out["junction_aa"])
    for region, name in REGION_FIELDS:
        out[name] = nt.get(region, "")
        out["%s_aa" % name] = aa.get(region, "")

    domain_offset = strand.find(domain) if strand and domain else -1
    if domain_offset >= 0:
        for name, (start, end) in region_spans(nt, domain_offset).items():
            out["%s_start" % name] = start
            out["%s_end" % name] = end

    read = record.get("read") or ""
    read_offset = strand.find(read) if strand and read else -1
    if read_offset >= 0 and domain_offset >= 0:
        found = [a[0] for gene, a in (record.get("alignments") or {}).items()
                 if a and a[0] is not None and not (gene == "D" and no_d)]
        pair = aligned_pair(strand, domain_offset, len(domain), read_offset, found)
        if pair:
            out["sequence_alignment"], out["germline_alignment"] = pair
            germline_aa = record.get("germlineAa") or ""
            # One amino acid per codon holds only while no gap shifts the frame. The
            # sequence's own translation needs only its own string ungapped. The germline's
            # translation comes from the ungapped domain, so it needs both strings ungapped:
            # a deletion adds germline bases the domain does not have.
            if ALIGNMENT_GAP in pair[0]:
                out["sequence_alignment_aa"] = ""
            if (ALIGNMENT_GAP not in pair[0] and ALIGNMENT_GAP not in pair[1]
                    and len(germline_aa) * 3 == len(domain)):
                out["germline_alignment_aa"] = germline_aa.replace(GERMLINE_GAP, "X")
    if read_offset >= 0:
        for gene in GENES:
            if gene == "d" and no_d:
                continue
            found = (record.get("alignments") or {}).get(gene.upper())
            if not found or found[0] is None:
                continue
            placed = gene_alignment(found[0], found[1], read_offset, len(strand))
            if placed is None:
                continue
            out["%s_cigar" % gene] = placed["cigar"]
            for f in ("sequence_start", "sequence_end", "germline_start", "germline_end"):
                out["%s_%s" % (gene, f)] = placed[f]
            if gene in ("v", "j"):
                out["%s_identity" % gene] = placed["identity"]
    return out


_UNSAFE = re.compile(r"[\t\r\n]+")


def property_columns(names: Iterable[str]) -> List[str]:
    """Header names for the sheet's columns. A name that would land on an AIRR field or
    repeat another keeps its text with a suffix, so no column is overwritten."""
    taken = set(COLUMNS) | AIRR_FIELDS
    out = []
    for name in names:
        base = _UNSAFE.sub(" ", name).strip() or "property"
        column, n = base, 1
        while column in taken:
            n += 1
            column = "%s_property" % base if n == 2 else "%s_property_%d" % (base, n - 1)
        taken.add(column)
        out.append(column)
    return out


def clean(value) -> str:
    """AIRR cells hold no tab or line break; a null is the empty string."""
    if value is None:
        return ""
    return _UNSAFE.sub(" ", str(value))


def write(path: str, rows: Iterable[Dict[str, object]], property_names: List[str]) -> int:
    """Writes the rows; each carries `properties`, one value per sheet column. Returns the
    number of rows written."""
    extra = property_columns(property_names)
    count = 0
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n",
                            quoting=csv.QUOTE_NONE, escapechar=None, quotechar=None)
        writer.writerow(COLUMNS + extra)
        for r in rows:
            values = list(r.get("properties") or [])
            values += [""] * (len(extra) - len(values))
            writer.writerow([clean(r.get(c, "")) for c in COLUMNS] + [clean(v) for v in values])
            count += 1
    return count
