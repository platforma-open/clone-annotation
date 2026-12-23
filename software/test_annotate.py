"""Checks for the boundary arithmetic and the ANARCI/MiXCR join.

Standard library only, so no virtual environment is needed. Not wired into
`pnpm test`, which has no python interpreter. Run it by hand from this directory:

    python3 test_annotate.py

The fixtures are invented. Residues are one letter per position, so every
region's expected content is computable and the assertions pin the real boundary
arithmetic rather than just the shape.
"""

import csv
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
sys.path.insert(0, SRC)

from regions import FEATURES, REGION_RANGES, WHOLE, build_regions  # noqa: E402

CODONS = {}
_B = "TCAG"
_A = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
for _i, _aa in enumerate(_A):
    CODONS[_B[_i // 16] + _B[_i // 4 % 4] + _B[_i % 4]] = _aa


def translate(nucleotide):
    return "".join(
        CODONS.get(nucleotide[i : i + 3], "X") for i in range(0, len(nucleotide) - 2, 3)
    )

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append("%s\n     got  %r\n     want %r" % (name, got, want))


def residue(position):
    """A letter that depends only on the position, so expectations are computable."""
    return "ACDEFGHIKLMNPQRSTVWY"[position % 20]


def numbered(first, last):
    labels = [str(n) for n in range(first, last + 1)]
    return labels, [residue(n) for n in range(first, last + 1)]


def expected(first, last, start, end):
    return "".join(residue(n) for n in range(max(first, start), min(last, end) + 1))


def test_boundaries_follow_the_scheme():
    labels, residues = numbered(1, 130)
    for scheme in ("imgt", "kabat", "chothia"):
        ranges = REGION_RANGES[scheme]["H"]
        regions, _ = build_regions(labels, residues, ranges)
        for region, (start, end) in ranges.items():
            check(
                "%s heavy %s" % (scheme, region),
                regions[region],
                expected(1, 130, start, end),
            )
        check(
            "%s whole domain is every region joined" % scheme,
            regions[WHOLE],
            "".join(regions[r] for r in FEATURES[1:]),
        )


def test_heavy_and_light_differ_under_kabat():
    labels, residues = numbered(1, 130)
    heavy, _ = build_regions(labels, residues, REGION_RANGES["kabat"]["H"])
    light, _ = build_regions(labels, residues, REGION_RANGES["kabat"]["KL"])
    if heavy["CDR1"] == light["CDR1"]:
        FAILURES.append("kabat heavy and light CDR1 should differ")


def test_gaps_and_insertions():
    labels = ["1", "2", "3", "111", "111A", "112"]
    residues = ["E", "-", "Q", "G", "S", "T"]
    regions, _ = build_regions(labels, residues, REGION_RANGES["imgt"]["H"])
    # A gap contributes nothing; an insertion code counts at the position it follows.
    check("gap dropped", regions["FR1"], "EQ")
    check("insertion kept in CDR3", regions["CDR3"], "GST")


def test_nucleotide_matches_the_amino_acid_it_came_from():
    """Every feature's nucleotide must translate back to its own amino acids."""
    labels, residues = numbered(1, 130)
    # A codon per residue, deterministic and distinct from the residue letters.
    nucleotide = "".join(
        [k for k, v in sorted(CODONS.items()) if v == residue(n)][0] for n in range(1, 131)
    )
    amino, bases = build_regions(
        labels, residues, REGION_RANGES["imgt"]["H"], lambda i: nucleotide[3 * i : 3 * i + 3], 0
    )
    for feature in FEATURES:
        check("%s length" % feature, len(bases[feature]), 3 * len(amino[feature]))
        check("%s translates back" % feature, translate(bases[feature]), amino[feature])


def test_the_domain_offset_is_honoured():
    """ANARCI's seqstart_index shifts which codon each residue maps to."""
    labels, residues = numbered(1, 3)
    nucleotide = "AAACCCGGGTTT"
    _, shifted = build_regions(
        labels, residues, REGION_RANGES["imgt"]["H"], lambda i: nucleotide[3 * i : 3 * i + 3], 1
    )
    check("offset skips the first codon", shifted["FR1"], "CCCGGGTTT")


def write_anarci(path, rows):
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [
        str(n) for n in range(1, 131)
    ]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for record, score in rows:
            writer.writerow(
                [record, "0", "H", score, "0"] + [residue(n) for n in range(1, 131)]
            )


def write_anarci_typed(path, rows, chain_type, residues=None):
    """Like write_anarci, but with a chain type and a per-row start, for the scFv
    tests where a light domain sits after a heavy one in the same read."""
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [
        str(n) for n in range(1, 131)
    ]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for record, score, start in rows:
            writer.writerow([record, "0", chain_type, score, str(start)]
                            + [(residues or {}).get(record, {}).get(n, residue(n))
                               for n in range(1, 131)])


def full_header(line):
    """A MiXCR main-table header line with the columns annotate.py requires on a Sanger
    set appended; rows that stop short read them as empty."""
    from annotate import MANY_READS_MIXCR_FIELDS, MIXCR_FIELDS
    columns = line.rstrip("\n").split("\t")
    columns += [c for name, c in MIXCR_FIELDS.items()
                if name not in MANY_READS_MIXCR_FIELDS and c not in columns]
    return "\t".join(columns) + "\n"


def run_annotate(work, report, extra):
    out = os.path.join(work, "annotation.json")
    subprocess.run(
        [sys.executable, os.path.join(SRC, "annotate.py"),
         "--report", report, "--scheme", "imgt", "--out", out] + extra,
        check=True, capture_output=True,
    )
    return json.load(open(out))


def test_the_summary_is_the_report_without_the_annotations():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "Plate1", "well": "A1", "chain": "IGH", "source": "merged"},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, [("m0|1", "120.0")])
    summary_path = os.path.join(work, "summary.json")

    full = run_annotate(work, report, ["--csv_h", csv_h, "--out_summary", summary_path])
    summary = json.load(open(summary_path))
    check("no annotations", "annotations" in summary, False)
    check("rest equal", summary, {k: v for k, v in full.items() if k != "annotations"})


def test_the_numbered_frame_wins_and_a_dead_sequence_is_not_blamed():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "Plate1", "well": "A1", "chain": "IGH", "source": "merged"},
        {"id": "m1", "plate": "Plate1", "well": "A2", "chain": "IGH", "source": "merged"},
        {"id": "m2", "plate": "Plate1", "well": "A3", "chain": "IGL", "source": "none"},
    ]}, open(report, "w"))

    csv_h = os.path.join(work, "h.csv")
    # m0 numbers in frame 4 only; m1 numbers in two frames and the better score wins.
    write_anarci(csv_h, [("m0|4", "120.0"), ("m1|1", "80.0"), ("m1|2", "130.0")])

    result = run_annotate(work, report, ["--csv_h", csv_h])
    by_id = {a["id"]: a for a in result["annotations"]}
    check("frame found", by_id["m0"]["frame"], 4)
    check("chain from shape", by_id["m0"]["observedChain"], "H")
    check("status", by_id["m0"]["status"], "Annotated")
    check("no fasta means no nucleotide", by_id["m0"].get("nt"), None)
    check("better score wins", by_id["m1"]["frame"], 2)
    check("no read is not a numbering failure", result["notNumbered"], [])
    check("dead sequence still listed", by_id["m2"]["status"], "Failed")


def write_partial_anarci(path, rows):
    """Like write_anarci, but each row numbers only positions 1..last."""
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [
        str(n) for n in range(1, 131)
    ]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for record, score, last in rows:
            writer.writerow([record, "0", "H", score, "0"]
                            + [residue(n) if n <= last else "-" for n in range(1, 131)])


def test_a_read_that_numbers_more_than_the_merge_replaces_it():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    alt = {"reads": ["P1_IGH_F_A1.ab1"], "length": 380, "meanQuality": 41.0,
           "qualityScale": "read"}
    json.dump({"sequences": [
        # The merge broke the frame halfway; the forward read is whole.
        {"id": "m0", "plate": "Plate1", "well": "A1", "chain": "IGH", "source": "merged",
         "reads": ["P1_IGH_F_A1.ab1", "P1_IGH_R_A1.ab1"], "length": 450, "mismatches": 0,
         "qualityScale": "consensus",
         "alternatives": [dict(alt, id="m0.forward", source="forward"),
                          dict(alt, id="m0.reverse", source="reverse")]},
        # Both whole: the merge stays, since two reads vouch for it.
        {"id": "m1", "plate": "Plate1", "well": "A2", "chain": "IGH", "source": "merged",
         "reads": ["a", "b"], "length": 450, "qualityScale": "consensus",
         "alternatives": [dict(alt, id="m1.forward", source="forward")]},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "h.csv")
    write_partial_anarci(csv_h, [("m0|1", "150.0", 80), ("m0.forward|0", "120.0", 128),
                                 ("m0.reverse|2", "90.0", 60),
                                 ("m1|0", "150.0", 128), ("m1.forward|0", "160.0", 128)])
    sequences_tsv = os.path.join(work, "sequences.tsv")
    result = run_annotate(work, report, ["--csv_h", csv_h, "--out_sequences_tsv", sequences_tsv])
    by_id = {a["id"]: a for a in result["annotations"]}
    check("the whole read's frame", by_id["m0"]["frame"], 0)
    check("whole domain", by_id["m0"]["domainComplete"], True)
    rows = {r["well"]: r for r in csv.DictReader(open(sequences_tsv), delimiter="\t")}
    check("source follows the winner", (rows["A1"]["source"], rows["A1"]["qualityScale"],
                                        rows["A1"]["mismatches"]), ("forward", "read", ""))
    check("the reason says why", rows["A1"]["note"],
          "The merge numbered less of the domain than the forward read")
    check("a whole merge stays", (rows["A2"]["source"], by_id["m1"]["frame"]), ("merged", 0))


def test_germline_joins_positionally_and_its_absence_is_reported():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "Plate1", "well": "A1", "chain": "IGH", "source": "merged"},
        {"id": "m1", "plate": "Plate1", "well": "A2", "chain": "IGH", "source": "merged"},
    ]}, open(report, "w"))

    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, [("m0|0", "120.0"), ("m1|0", "120.0")])

    # The preset contributes its own columns first and puts the requested
    # fields after them, so the names are what the reader has to go on.
    mixcr = os.path.join(work, "alignments.tsv")
    with open(mixcr, "w") as handle:
        handle.write(full_header("readId\ttargetSequences\taaSeqCDR3\ttopChains\tdescrsR1"
                                 "\tbestVGene\tbestDGene\tbestJGene"
                                 "\tbestVHit\tbestDHit\tbestJHit\tbestVHitScore\tbestVAlignment\n"))
        handle.write("0\tACGT\tCARDY\tIGH\tm0\tIGHV3-23\t-\tIGHJ4"
                     "\tIGHV3-23*00\t-\tIGHJ4*00\t900\tSA63G\n")

    result = run_annotate(work, report, ["--csv_h", csv_h, "--mixcr", mixcr])
    by_id = {a["id"]: a for a in result["annotations"]}
    check("v gene", by_id["m0"]["vGene"], "IGHV3-23")
    check("j gene", by_id["m0"]["jGene"], "IGHJ4")
    check("v hit keeps the allele", by_id["m0"]["vHit"], "IGHV3-23*00")
    check("j hit keeps the allele", by_id["m0"]["jHit"], "IGHJ4*00")
    check("a dash is no gene", by_id["m0"].get("dGene"), None)
    check("a dash is no hit", by_id["m0"].get("dHit"), None)
    check("departures carried", by_id["m0"]["vAlignment"], "SA63G")
    check("no germline leaves no gene", by_id["m1"].get("vGene"), None)
    check("regions survive without germline", by_id["m1"]["status"], "Annotated")
    check("absence reported", result["notAligned"], ["Plate1 A2 IGH"])


# The parameterised mutation headers MiXCR writes, in the "field(feature)" form
# read_mixcr builds. Kept beside the test so a change to the feature strings in
# annotate.py shows up here.
MUTATION_HEADER = {
    "nMutationsCount{FR1Begin:FR3End}": "7",
    "nMutationsRate{FR1Begin:FR3End}": "0.05",
    "aaMutationsCount{FR1Begin:FR3End}": "3",
    "aaMutationsRate{FR1Begin:FR3End}": "0.02",
    "nMutationsCountFR4": "1",
    "nMutationsRateFR4": "0.01",
    "aaMutationsCountFR4": "0",
    "aaMutationsRateFR4": "0.0",
    "nMutationsCount{FR1Begin:FR3End},FR4": "8",
    "aaMutationsCountCDR1,CDR2": "2",
    "aaMutationsCountFR1,FR2,FR3,FR4": "1",
}


def test_mutation_and_germline_columns_join_each_sequence():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "P1", "well": "A1", "chain": "IGH", "source": "merged"},
    ]}, open(report, "w"))

    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, [("m0|0", "120.0")])

    # The constant region, the isotype and every mutation field, after the preset's
    # own columns so position cannot be relied on.
    mixcr = os.path.join(work, "alignments.tsv")
    gene_cols = ["descrsR1", "topChains", "bestVGene", "bestJGene", "bestCGene",
                 "bestVHit", "bestJHit", "bestCHit", "isotypePrimary"]
    gene_vals = ["m0", "IGH", "IGHV3-23", "IGHJ4", "IGHG1",
                 "IGHV3-23*00", "IGHJ4*00", "IGHG1*00", "IgG"]
    mut_cols = list(MUTATION_HEADER)
    # A heavy chain: VD and DJ junctions present, VJ empty.
    junction = {"nLengthVJJunction": "", "nLengthVDJunction": "3", "nLengthDJJunction": "4"}
    jun_cols = list(junction)
    with open(mixcr, "w") as handle:
        handle.write(full_header("\t".join(gene_cols + mut_cols + jun_cols)))
        handle.write("\t".join(gene_vals + [MUTATION_HEADER[c] for c in mut_cols]
                               + [junction[c] for c in jun_cols]) + "\n")

    sequences_tsv = os.path.join(work, "sequences.tsv")
    result = run_annotate(work, report,
                          ["--csv_h", csv_h, "--mixcr", mixcr,
                           "--out_sequences_tsv", sequences_tsv])
    e = {a["id"]: a for a in result["annotations"]}["m0"]
    check("c gene without allele", e["cGene"], "IGHG1")
    check("c hit with allele", e["cHit"], "IGHG1*00")
    check("isotype", e["isotype"], "IgG")
    check("v nt mutation count", e["vNtMutCount"], "7")
    check("v nt mutation rate", e["vNtMutRate"], "0.05")
    check("v aa mutation count", e["vAaMutCount"], "3")
    check("j nt mutation count", e["jNtMutCount"], "1")
    check("j aa count of zero is kept", e["jAaMutCount"], "0")
    check("total nt mutations", e["nMutations"], "8")
    check("cdr aa mutations", e["nAaMutCDR"], "2")
    check("fwr aa mutations", e["nAaMutFWR"], "1")
    check("cdr fraction of all aa mutations", e["fractionCDRMutations"], round(2 / 3, 4))
    check("vd junction length", e["vdJunctionLen"], "3")
    check("dj junction length", e["djJunctionLen"], "4")
    check("total added is vd plus dj", e["totalAddedNt"], 7)
    check("cdr3 aa length matches the region", e["cdr3LenAa"], len(e["aa"]["CDR3"]))

    with open(sequences_tsv) as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    head = rows[0]
    row = dict(zip(head, rows[1]))
    check("sequence table has the isotype column", "isotype" in head, True)
    check("sequence table has the mutation column", "nMutations" in head, True)
    check("sequence row carries the mutation count", row["nMutations"], "8")
    check("sequence row carries the fraction", row["fractionCDRMutations"],
          str(round(2 / 3, 4)))


# 40 shared bases, long enough to clear MIN_SEGMENT_OVERLAP.
_SEG_CORE = "ACGTTGCAAGCTTACGGATCCGTACCATGGAACTGCAGTC"


def test_segments_are_rebased_onto_the_blocks_vdjregion():
    from annotate import project_segments, parse_markup, encode_markup
    # MiXCR's window carries two extra bases at the 5' end vs the block's.
    mixcr_vdj = "GG" + _SEG_CORE
    own_vdj = _SEG_CORE
    # V covers window positions 0..27, J covers 27..40; offset is two.
    out = project_segments(encode_markup([("1", 0, 27), ("3", 27, 13)]),
                           mixcr_vdj, own_vdj)
    ents = parse_markup(out)
    # V clipped at the 5' trim; J stretched to the region end (FR4 is J).
    check("V span rebased and clipped to the block's region", ents[0], ("1", 0, 25))
    check("J span stretched to the region end", ents[1], ("3", 25, 15))


def test_segments_v_is_stretched_over_the_uncovered_fr1():
    from annotate import project_segments, parse_markup, encode_markup
    # MiXCR measured segments on CDR1Begin:FR4End, which starts ten bases into the
    # block's VDJRegion: those ten are FR1, part of V. V must cover them.
    own_vdj = "GGGGGGGGGG" + _SEG_CORE
    mixcr_vdj = _SEG_CORE
    out = project_segments(encode_markup([("1", 0, 27), ("3", 27, 13)]),
                           mixcr_vdj, own_vdj)
    ents = parse_markup(out)
    check("V stretched back over FR1 to the region start", ents[0], ("1", 0, 37))
    check("J span rebased", ents[1], ("3", 37, 13))


def test_segments_project_when_the_regions_stagger():
    from annotate import project_segments, parse_markup, encode_markup
    # ANARCI's region has three 5' bases MiXCR trimmed; MiXCR has three 3' bases
    # ANARCI trimmed. Neither contains the other, so the old exact match failed.
    own_vdj = "AAA" + _SEG_CORE
    mixcr_vdj = _SEG_CORE + "TTT"
    out = project_segments(encode_markup([("1", 0, 20), ("3", 20, 20)]),
                           mixcr_vdj, own_vdj)
    ents = parse_markup(out)
    check("V stretched over the block's 5' bases", ents[0], ("1", 0, 23))
    check("J span rebased", ents[1], ("3", 23, 20))


def test_segments_project_through_an_internal_mismatch():
    from annotate import project_segments, parse_markup, encode_markup
    core = _SEG_CORE + "TTACGCATGCATGCTAGCTAGCATCGATCGATCGTAGCTA"  # 80 bases
    own_vdj = core
    # One base differs in the middle; the two still line up at offset zero.
    mixcr_vdj = core[:40] + "N" + core[41:]
    out = project_segments(encode_markup([("1", 0, 50), ("3", 50, 30)]),
                           mixcr_vdj, own_vdj)
    ents = parse_markup(out)
    check("V span spans the mismatch", ents[0], ("1", 0, 50))
    check("J span rebased", ents[1], ("3", 50, 30))


def test_read_mixcr_captures_the_segment_window_columns():
    # MiXCR renames the window feature in the header ({CDR1Begin:CDR3End} becomes
    # CDR1_TO_CDR3), so the markup column is found by prefix and paired with its
    # own nSeq, whatever the window is called.
    from annotate import read_mixcr
    work = tempfile.mkdtemp()
    path = os.path.join(work, "alignments.tsv")
    with open(path, "w") as handle:
        handle.write(full_header("descrsR1\ttopChains\tnSeqCDR1_TO_CDR3\t"
                                 "nAnnotationOfSegmentsForCDR1_TO_CDR3\t"
                                 "bestVAlignment\tbestDAlignment\tbestJAlignment\ttargetSequences\n"))
        handle.write("r0\tIGL\tACGTACGT\t1:0+5|3:5+3\t"
                     "0|8|8|0|8|SA2G|50.0\t\t0|4|4|8|12||20.0\tACGTACGTGGGG\n")
    hits = read_mixcr(path)
    check("the segment window nucleotides are read", hits["r0"]["mixcrVdjNt"], "ACGTACGT")
    check("the segment markup is read", hits["r0"]["mixcrSegmentsNt"], "1:0+5|3:5+3")
    # The germline is rebuilt from the raw alignments, so read_mixcr captures them
    # and the read they align to.
    check("the V alignment is read", hits["r0"]["vAlignment"], "0|8|8|0|8|SA2G|50.0")
    check("the J alignment is read", hits["r0"]["jAlignment"], "0|4|4|8|12||20.0")
    check("the read sequence is read", hits["r0"]["readSequence"], "ACGTACGTGGGG")


def test_segments_empty_when_the_regions_do_not_line_up():
    from annotate import project_segments
    check("unrelated regions share nothing, so no markup",
          project_segments("1:0+5", "C" * 40, "A" * 40), "")
    check("no markup yields no markup",
          project_segments("", _SEG_CORE, _SEG_CORE), "")


def test_germline_marks_substitutions_and_gaps_the_uncovered_flank():
    from annotate import project_germline, GERMLINE_GAP
    # Ten FR1-like bases before the domain. The read (the sample) covers the last forty
    # positions; the germline over it differs from the sample at position 5.
    own_vdj = "GGGGGGGGGG" + _SEG_CORE
    read = _SEG_CORE
    germline = _SEG_CORE[:5] + "A" + _SEG_CORE[6:]
    out = project_germline(read, germline, own_vdj)
    check("germline string has the region's length", len(out), len(own_vdj))
    check("the uncovered flank is a gap, not a match", out[:10], GERMLINE_GAP * 10)
    check("the covered span carries the germline, differences included", out[10:], germline)


def test_germline_covered_span_carries_matches_too():
    from annotate import project_germline, GERMLINE_GAP
    # No mutations: the covered span carries the germline (equal to the sample, drawn as
    # matches), and the two uncovered bases before it are a gap.
    out = project_germline(_SEG_CORE, _SEG_CORE, "GG" + _SEG_CORE)
    check("uncovered prefix is a gap", out[:2], GERMLINE_GAP * 2)
    check("covered span carries the germline", out[2:], _SEG_CORE)


def test_germline_carries_a_gap_in_the_window_through():
    from annotate import project_germline, GERMLINE_GAP
    # A gap inside the germline (the junction) is kept, not turned into a match, once the
    # germline is projected onto the block's VDJRegion.
    read = _SEG_CORE
    germline = _SEG_CORE[:20] + GERMLINE_GAP * 5 + _SEG_CORE[25:]
    out = project_germline(read, germline, "GG" + _SEG_CORE)
    check("the gap inside the germline survives the projection",
          out[2 + 20:2 + 25], GERMLINE_GAP * 5)


def test_germline_places_a_heavily_mutated_read_via_the_read():
    from annotate import project_germline
    # The germline differs from the sample every third base, so no long germline run matches
    # own_vdj; matching the germline would place nothing. The read is the sample and matches
    # own_vdj fully, so the offset from the read still places the germline.
    own_vdj = "GG" + _SEG_CORE
    read = _SEG_CORE
    germline = "".join(("T" if c != "T" else "A") if i % 3 == 0 else c
                       for i, c in enumerate(_SEG_CORE))
    out = project_germline(read, germline, own_vdj)
    check("a heavily mutated read still places, via the read offset", out[2:], germline)


def test_germline_empty_when_it_does_not_line_up():
    from annotate import project_germline
    check("a read unrelated to the region yields nothing",
          project_germline("C" * 20, "C" * 20, "A" * 40), "")
    check("no read yields nothing", project_germline("", "", _SEG_CORE), "")


def test_parse_alignment_reads_ranges_and_mutations():
    from annotate import parse_alignment
    # seq1From|seq1To|seq1Size|seq2From|seq2To|mutations|score. seq1 is the germline,
    # seq2 the read. One substitution: germline G at position 121 reads as A.
    g0, g1, r0, r1, muts = parse_alignment("70|372|393|5|307|SG121A|2759.0")
    check("germline range", (g0, g1), (70, 372))
    check("read range", (r0, r1), (5, 307))
    check("the substitution is parsed", muts, [("S", 121, "G", "A")])
    check("an empty alignment is nothing", parse_alignment(""), None)
    check("a value with no fields is nothing", parse_alignment("no-pipes"), None)
    check("no mutations is an empty list",
          parse_alignment("0|5|5|0|5||100.0")[4], [])


def test_reconstruct_germline_marks_a_substitution():
    from annotate import reconstruct_germline_over_read
    # The read matches germline everywhere but position 2, where germline is A. A match
    # copies the read base (it equals germline); the substitution writes the germline A.
    read = "ACGTACGT"
    out = reconstruct_germline_over_read(read, ["0|8|8|0|8|SA2G|50.0"])
    check("the germline over the read, with the substitution base", out, "ACATACGT")


def test_reconstruct_germline_gaps_an_inserted_read_base():
    from annotate import reconstruct_germline_over_read, GERMLINE_GAP
    # The read carries an extra T before germline position 2. That read base has no
    # germline, so it becomes a gap; the rest is the matching germline.
    read = "ACTGT"
    out = reconstruct_germline_over_read(read, ["0|4|4|0|5|IT2|50.0"])
    check("the inserted read base is a gap", out[2], GERMLINE_GAP)
    check("the bases around it carry the germline", out[:2] + out[3:], "ACGT")


def test_reconstruct_germline_leaves_the_junction_between_genes_a_gap():
    from annotate import reconstruct_germline_over_read, GERMLINE_GAP
    # V covers the read start, J the read end; the junction between them has no gene,
    # so it stays a gap. This is what lets CDR3 show "no germline" honestly.
    read = "ACGTACGTGGGG"
    out = reconstruct_germline_over_read(
        read, ["0|5|5|0|5||50.0", "", "0|4|4|8|12||20.0"])
    check("V covers the read start", out[:5], "ACGTA")
    check("the junction is a gap", out[5:8], GERMLINE_GAP * 3)
    check("J covers the read end", out[8:], "GGGG")


def test_reconstruct_germline_empty_without_an_alignment():
    from annotate import reconstruct_germline_over_read
    check("no read is nothing", reconstruct_germline_over_read("", ["0|5|5|0|5||1.0"]), "")
    check("no alignment is nothing", reconstruct_germline_over_read("ACGT", ["", ""]), "")


def test_translate_germline_gaps_a_codon_holding_a_gap():
    from annotate import translate_germline
    # Codon by codon in frame. A codon with a gap has no germline residue, so it stays
    # a gap; the full codons translate normally.
    out = translate_germline("GCAATGG.GGGG")   # GCA=A, ATG=M, G.G=gap, GGG=G
    check("the germline residues, with the gapped codon left a gap", out, "AM.G")


def test_segments_from_alignments_shows_a_v_only_read():
    from annotate import segments_from_alignments, parse_markup
    # V aligns over the first 40 bases; the 10-base junction after it has no gene. The
    # segment track still shows V, rather than nothing, so the V gene can be named.
    own = _SEG_CORE + "TTTTTGGGGG"
    v = "0|40|40|0|40||100.0"
    out = segments_from_alignments(own, [("V", v), ("D", ""), ("J", "")], own)
    check("a V-only read gets a V segment, the junction left blank",
          parse_markup(out), [("1", 0, 40)])


def test_segments_from_alignments_v_and_j_leave_the_rest_blank():
    from annotate import segments_from_alignments, parse_markup
    # V at the start, J later, a junction between and a tail after J. V is stretched back to
    # the region start (FR1 is V); J is not stretched forward, so the tail stays unlabelled.
    v_body, junction, j_body, tail = _SEG_CORE, "TTTTTGGGGG", "ACACACACACACACACAC", "CCCCCCCC"
    own = v_body + junction + j_body + tail
    v = "0|40|40|0|40||100.0"
    j = "0|18|18|50|68||50.0"
    out = segments_from_alignments(own, [("V", v), ("D", ""), ("J", j)], own)
    # parse_markup gives (id, start, length): V covers 0..40, J covers 50..68 (length 18).
    check("V and J mark their own spans, junction and tail left blank",
          parse_markup(out), [("1", 0, 40), ("3", 50, 18)])


def test_segments_from_alignments_ignores_an_over_extended_v_tail():
    from annotate import segments_from_alignments, parse_markup
    # The V alignment runs past its body: a 16-base insertion, then a spurious 4-base match.
    # The longest templated run is the real body, so the stray tail match is left out.
    own = _SEG_CORE + "TTTTTGGGGGTTTTTGGGGG"
    muts = "".join("IA40" for _ in range(16))
    v = "0|44|44|0|60|%s|100.0" % muts
    out = segments_from_alignments(own, [("V", v), ("D", ""), ("J", "")], own)
    check("the over-extended V keeps only its real body",
          parse_markup(out), [("1", 0, 40)])


def test_read_flanks_forward_frame():
    from annotate import read_flanks
    # A read with a 5' leader of 5 and a 3' tail of 7 around a 16-base domain.
    domain = "ACGTACGTACGTACGT"
    read = "GGGGG" + domain + "TTTTTTT"
    check("forward-frame flanks are the read outside the domain", read_flanks(read, 0, domain), (5, 7))


def test_read_flanks_reverse_frame():
    from annotate import read_flanks, reverse_complement
    # For a reverse frame the domain sits on the other strand; the flanks are reported in
    # that strand's orientation (5' before the domain, 3' after).
    domain = "ACGTACGTACGTACGT"
    strand = "GG" + domain + "TTTT"
    read = reverse_complement(strand)
    check("reverse-frame flanks, in strand orientation", read_flanks(read, 4, domain), (2, 4))


def test_read_flanks_absent_when_not_placed():
    from annotate import read_flanks
    check("a domain not in the read is nothing", read_flanks("ACGTACGT", 0, "TTTTTT"), None)
    check("no read is nothing", read_flanks("", 0, "ACGT"), None)
    check("no domain is nothing", read_flanks("ACGT", 0, ""), None)


def test_trim_domain_nt_span_counts_non_gap_residues():
    import trim
    # offset is frame % 3; residue i is the codon at offset + 3*i. 10 residues from start 7.
    check("forward span", trim.domain_nt_span(0, 7, ["A"] * 10), (21, 51))
    check("frame offset shifts the span", trim.domain_nt_span(1, 2, ["A"] * 5), (7, 22))
    check("gaps do not count", trim.domain_nt_span(0, 0, ["A", "-", "A"]), (0, 6))


def test_trim_cuts_the_leader_and_the_tail():
    import trim
    # A 21 nt leader, a 30 nt domain (10 residues from protein index 7), a 48 nt tail.
    read = "A" * 21 + "C" * 30 + "G" * 48
    best = ("H", 0, (["1"] * 10, ["A"] * 10, 100.0, 7, "H"), 100.0)
    # Span (21, 51); with the 9 nt margin the cut is read[12:60].
    check("the leader and tail are cut to the domain plus a margin",
          trim.trim(read, best), "A" * 9 + "C" * 30 + "G" * 9)


def test_trim_uses_the_numbered_strand_for_a_reverse_frame():
    import trim
    from annotate import reverse_complement
    strand = "A" * 21 + "C" * 30 + "G" * 48
    read = reverse_complement(strand)
    best = ("H", 3, (["1"] * 10, ["A"] * 10, 100.0, 7, "H"), 100.0)
    check("a reverse frame is cut on its own strand, domain forward",
          trim.trim(read, best), "A" * 9 + "C" * 30 + "G" * 9)


def test_pick_frame_tuple_matches_what_trim_and_annotate_unpack():
    # A real read_anarci -> pick_frame path. The trim tests above hand-build the
    # tuple; this one reads it, so a change to read_anarci's arity breaks here
    # rather than silently in the nucleotide forms' trim at run time.
    from annotate import pick_frame, read_anarci
    work = tempfile.mkdtemp()
    path = os.path.join(work, "anarci_H.csv")
    with open(path, "w") as h:
        h.write("Id,domain_no,hmm_species,chain_type,e-value,score,seqstart_index,seqend_index,1,2,3\n")
        h.write("s00001|0,0,human,H,1e-50,100.0,0,9,A,C,D\n")
    best = pick_frame("s00001", {"H": read_anarci(path)})
    check("a domain was found", best is not None, True)
    _bucket, _frame, found, _score = best
    check("the found tuple has five parts", len(found), 5)
    _labels, _residues, _sc, _start, chain_type = found
    check("the chain type is read from the CSV", chain_type, "H")


def test_scfv_split_finds_a_heavy_and_a_light_domain_in_one_read():
    from annotate import scfv_split
    labels, residues = numbered(1, 130)
    by_bucket = {
        "H": {"s|0": (labels, residues, 150.0, 0, "H")},
        "KL": {"s|0": (labels, residues, 120.0, 150, "K")},
    }
    picks = scfv_split("s", by_bucket, "imgt")
    check("two domains found", len(picks), 2)
    check("heavy comes first by position", (picks[0][0], picks[0][2][3]), ("H", 0))
    check("light comes second", (picks[1][0], picks[1][2][3]), ("KL", 150))


def test_scfv_split_leaves_a_single_chain_as_one_pick():
    from annotate import pick_frame, scfv_split
    labels, residues = numbered(1, 130)
    by_bucket = {"H": {"s|0": (labels, residues, 150.0, 0, "H")}}
    picks = scfv_split("s", by_bucket, "imgt")
    check("one domain, one pick", len(picks), 1)
    check("the pick is exactly what pick_frame returns", picks[0], pick_frame("s", by_bucket))


def test_scfv_split_rejects_a_truncated_second_domain():
    from annotate import scfv_split
    whole_labels, whole_res = numbered(1, 130)
    part_labels, part_res = numbered(1, 80)  # no CDR3 or FR4: not a whole domain
    by_bucket = {
        "H": {"s|0": (whole_labels, whole_res, 150.0, 0, "H")},
        "KL": {"s|0": (part_labels, part_res, 120.0, 150, "K")},
    }
    picks = scfv_split("s", by_bucket, "imgt")
    check("a fragment is not a pair", len(picks), 1)
    check("the whole domain is kept", picks[0][0], "H")


def test_scfv_split_rejects_overlapping_domains():
    from annotate import scfv_split
    labels, residues = numbered(1, 130)
    by_bucket = {
        "H": {"s|0": (labels, residues, 150.0, 0, "H")},
        "KL": {"s|0": (labels, residues, 120.0, 50, "K")},  # starts inside the heavy span
    }
    picks = scfv_split("s", by_bucket, "imgt")
    check("overlapping calls are not a pair", len(picks), 1)


def test_scfv_read_becomes_two_construct_paired_entries():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "scFv", "source": "merged"},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "anarci_H.csv")
    csv_kl = os.path.join(work, "anarci_KL.csv")
    write_anarci_typed(csv_h, [("s0|0", "150.0", 0)], "H")     # heavy domain at the start
    write_anarci_typed(csv_kl, [("s0|0", "120.0", 150)], "K")  # light domain after the linker
    seq_tsv = os.path.join(work, "sequences.tsv")
    pairs_tsv = os.path.join(work, "pairs.tsv")
    result = run_annotate(work, report, [
        "--csv_h", csv_h, "--csv_kl", csv_kl, "--amino-acid",
        "--out_sequences_tsv", seq_tsv, "--out_pairs_tsv", pairs_tsv])

    ann = result["annotations"]
    check("one read makes two entries", len(ann), 2)
    check("a heavy and a light domain", sorted(a["observedChain"] for a in ann), ["H", "KL"])
    check("both are construct-paired", sorted(a["pairStatus"] for a in ann), ["Paired", "Paired"])

    rows = list(csv.DictReader(open(seq_tsv), delimiter="\t"))
    check("two sequence rows, keyed apart by side",
          sorted(r["sequenceKey"] for r in rows), ["P1|A1|scFv|H", "P1|A1|scFv|KL"])

    pairs = list(csv.DictReader(open(pairs_tsv), delimiter="\t"))
    check("the two domains collapse into one pair", len(pairs), 1)
    check("the pair carries both chains",
          (pairs[0]["heavy_aa_VDJRegion"] != "", pairs[0]["light_aa_VDJRegion"] != ""),
          (True, True))


def test_trim_splits_an_scfv_into_one_record_per_domain():
    import trim
    work = tempfile.mkdtemp()
    seqs = os.path.join(work, "sequences.fasta")
    open(seqs, "w").write(">s0\n%s\n" % ("ACG" * 300))  # long enough for both domains
    csv_h = os.path.join(work, "anarci_H.csv")
    csv_kl = os.path.join(work, "anarci_KL.csv")
    write_anarci_typed(csv_h, [("s0|0", "150.0", 0)], "H")
    write_anarci_typed(csv_kl, [("s0|0", "120.0", 150)], "K")
    out = os.path.join(work, "trimmed.fasta")
    trim.main(["--sequences", seqs, "--scheme", "imgt",
               "--csv_h", csv_h, "--csv_kl", csv_kl, "--out", out])
    records = [line[1:].strip() for line in open(out) if line.startswith(">")]
    check("one trimmed record per domain, keyed by side", sorted(records), ["s0::H", "s0::KL"])


def test_scfv_germline_attaches_to_each_domain():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "scFv", "source": "merged"},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "anarci_H.csv")
    csv_kl = os.path.join(work, "anarci_KL.csv")
    write_anarci_typed(csv_h, [("s0|0", "150.0", 0)], "H")
    write_anarci_typed(csv_kl, [("s0|0", "120.0", 150)], "K")
    mixcr = os.path.join(work, "alignments.tsv")
    with open(mixcr, "w") as handle:  # each domain aligned on its own, keyed by side
        handle.write(full_header("descrsR1\ttopChains\tbestVGene\tbestVHit\n"))
        handle.write("s0::H\tIGH\tIGHV3-23\tIGHV3-23*00\n")
        handle.write("s0::KL\tIGK\tIGKV1-5\tIGKV1-5*00\n")
    ann = run_annotate(work, report, ["--csv_h", csv_h, "--csv_kl", csv_kl,
                                      "--amino-acid", "--mixcr", mixcr])["annotations"]
    by_side = {a["observedChain"]: a for a in ann}
    check("the heavy domain gets its own germline gene", by_side["H"].get("vGene"), "IGHV3-23")
    check("the light domain gets its own germline gene", by_side["KL"].get("vGene"), "IGKV1-5")


def test_scfv_split_orders_a_light_first_construct_by_position():
    from annotate import scfv_split
    labels, residues = numbered(1, 130)
    by_bucket = {
        "H": {"s|0": (labels, residues, 150.0, 150, "H")},
        "KL": {"s|0": (labels, residues, 120.0, 0, "K")},
    }
    picks = scfv_split("s", by_bucket, "imgt")
    check("a VL-linker-VH read is still a pair", len(picks), 2)
    check("the light domain comes first", [p[0] for p in picks], ["KL", "H"])


def test_scfv_split_ignores_a_partner_in_another_frame():
    from annotate import scfv_split
    labels, residues = numbered(1, 130)
    by_bucket = {
        "H": {"s|0": (labels, residues, 150.0, 0, "H")},
        "KL": {"s|1": (labels, residues, 120.0, 150, "K")},
    }
    picks = scfv_split("s", by_bucket, "imgt")
    check("domains in two frames are not one construct", len(picks), 1)
    check("the best domain is kept", picks[0][0], "H")


def scfv_run(work, sequences, extra=()):
    """annotate over reads that each carry a heavy then a light domain."""
    report = os.path.join(work, "report.json")
    json.dump({"sequences": sequences}, open(report, "w"))
    csv_h = os.path.join(work, "anarci_H.csv")
    csv_kl = os.path.join(work, "anarci_KL.csv")
    write_anarci_typed(csv_h, [(s["id"] + "|0", "150.0", 0) for s in sequences], "H")
    write_anarci_typed(csv_kl, [(s["id"] + "|0", "120.0", 150) for s in sequences], "K")
    return run_annotate(work, report, ["--csv_h", csv_h, "--csv_kl", csv_kl,
                                       "--amino-acid"] + list(extra))


def test_a_chain_label_does_not_flag_an_scfv_domain():
    work = tempfile.mkdtemp()
    ann = scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "H", "source": "merged"},
    ])["annotations"]
    check("neither domain is a chain mismatch",
          [a.get("chainMismatch", False) for a in ann], [False, False])


def test_two_scfv_reads_in_one_well_are_two_pairs():
    work = tempfile.mkdtemp()
    ann = scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "H", "source": "merged",
         "pairKey": "P1|A1"},
        {"id": "s1", "plate": "P1", "well": "A1", "chain": "L", "source": "merged",
         "pairKey": "P1|A1"},
    ])["annotations"]
    check("all four domains are paired", [a["pairStatus"] for a in ann], ["Paired"] * 4)
    partner = {a["id"] + a["sideTag"]: a["pairedWith"] for a in ann}
    check("each domain pairs within its own read",
          (partner["s0H"], partner["s1KL"]), ("P1|A1|H|KL", "P1|A1|L|H"))


def test_two_scfv_reads_in_one_well_export_two_pairs_not_four():
    work = tempfile.mkdtemp()
    pairs_tsv = os.path.join(work, "pairs.tsv")
    scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "H", "source": "merged",
         "pairKey": "P1|A1"},
        {"id": "s1", "plate": "P1", "well": "A1", "chain": "L", "source": "merged",
         "pairKey": "P1|A1"},
    ], ["--out_pairs_tsv", pairs_tsv])
    rows = list(csv.DictReader(open(pairs_tsv), delimiter="\t"))
    check("one pair row per read, no crossed pairs", len(rows), 2)


def test_an_scfv_constant_call_goes_to_the_domain_of_its_locus():
    work = tempfile.mkdtemp()
    mixcr = os.path.join(work, "alignments.tsv")
    with open(mixcr, "w") as handle:
        handle.write(full_header("descrsR1\ttopChains\tbestVGene\tbestVHit\n"))
        handle.write("s0::H\tIGH\tIGHV3-23\tIGHV3-23*00\n")
        handle.write("s0::KL\tIGK\tIGKV1-5\tIGKV1-5*00\n")
    constant = os.path.join(work, "constant.tsv")
    with open(constant, "w") as handle:  # the constant align keys the whole read
        handle.write("descrsR1\tbestCGene\tbestCHit\tisotypePrimary\n")
        handle.write("s0\tIGHG1\tIGHG1*00\tIgG1\n")
    ann = scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "", "source": "merged"},
    ], ["--mixcr", mixcr, "--constant", constant])["annotations"]
    by_side = {a["observedChain"]: a for a in ann}
    check("the heavy domain gets the IGH constant",
          (by_side["H"].get("cGene"), by_side["H"].get("isotype")), ("IGHG1", "IgG1"))
    check("the light domain gets no heavy constant", by_side["KL"].get("cGene"), None)


def test_an_unlabelled_scfv_run_reports_pairs():
    work = tempfile.mkdtemp()
    result = scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "", "source": "merged"},
    ])
    check("the Pairs view is offered", result["paired"], True)


def test_the_run_pairing_names_an_scfv_run_construct():
    work = tempfile.mkdtemp()
    out = os.path.join(work, "pairing.json")
    scfv_run(work, [
        {"id": "s0", "plate": "P1", "well": "A1", "chain": "", "source": "merged"},
    ], ["--out_pairing", out])
    check("an scFv run is construct", json.load(open(out)), "construct")


def test_trim_keeps_the_whole_read_without_numbering():
    import trim
    check("no numbering leaves the read whole", trim.trim("ACGTACGT", None), "ACGTACGT")
    check("no read stays empty", trim.trim("", ("H", 0, ([], [], 0.0, 0), 0.0)), "")


def test_read_constant_keys_c_gene_and_isotype_by_read():
    from annotate import read_constant
    import tempfile, os
    path = os.path.join(tempfile.mkdtemp(), "constant.tsv")
    with open(path, "w") as handle:
        handle.write("descrsR1\tbestCGene\tbestCHit\tisotypePrimary\n")
        handle.write("s1\tIGHG1\tIGHG1*00\tIgG\n")       # a real constant
        handle.write("s2\t\t\t\n")                        # tail not a constant: empty
    out = read_constant(path)
    check("a real constant is read by id", out.get("s1"),
          {"cGene": "IGHG1", "cHit": "IGHG1*00", "isotype": "IgG"})
    check("an empty constant is left out", "s2" in out, False)


def test_markup_round_trips_through_base36():
    from annotate import parse_markup, encode_markup
    check("base36 encode", encode_markup([("1", 36, 72)]), "1:10+20")
    check("base36 decode", parse_markup("1:10+20"), [("1", 36, 72)])
    check("missing length defaults to one", parse_markup("2:5"), [("2", 5, 1)])


def test_a_missing_mutation_header_is_not_guessed():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "P1", "well": "A1", "chain": "IGH", "source": "merged"},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, [("m0|0", "120.0")])

    # Only the gene calls, none of the mutation columns.
    mixcr = os.path.join(work, "alignments.tsv")
    with open(mixcr, "w") as handle:
        handle.write(full_header("descrsR1\ttopChains\tbestVGene\tbestVHit\n"))
        handle.write("m0\tIGH\tIGHV3-23\tIGHV3-23*00\n")

    e = {a["id"]: a for a in
         run_annotate(work, report, ["--csv_h", csv_h, "--mixcr", mixcr])["annotations"]}["m0"]
    check("gene still read", e["vGene"], "IGHV3-23")
    check("no mutation count invented", e.get("vNtMutCount"), None)
    check("no fraction invented", e.get("fractionCDRMutations"), None)


def sequence(seq_id, plate, well, chain, pair_key, observed=None):
    e = {"id": seq_id, "plate": plate, "well": well, "declaredChain": chain,
         "pairKey": pair_key}
    if observed:
        e["observedChain"] = observed
    return e


def test_a_sequence_and_a_pair_carry_their_qc_reason():
    import csv as _csv
    from annotate import pair_up, sequence_reason, write_pairs
    heavy = dict(sequence("m0", "P1", "A1", "IGH", "k1", "H"), status="Annotated",
                 domainComplete=True)
    check("a clean chain", sequence_reason(heavy, {"source": "merged"}), "Passed")
    check("no read", sequence_reason(heavy, {"source": "none"}), "Low read quality")
    stopped = dict(heavy, stopRegion="CDR3")
    check("its own reason", sequence_reason(stopped, {"source": "merged"}), "Non productive")
    rows = [heavy]
    pair_up(rows, True)
    verdicts = [{"plate": "P1", "well": "A1", "verdict": "Failed", "reason": "Missing chain"}]
    out = os.path.join(tempfile.mkdtemp(), "pairs.tsv")
    write_pairs(out, rows, [{"id": "m0"}], verdicts)
    table = list(_csv.DictReader(open(out), delimiter="\t"))
    check("the pair takes the well's reason", table[0]["qcReason"], "Missing chain")


def test_the_plate_map_fills_every_well_and_splits_the_chains():
    import csv as _csv
    from annotate import write_wells
    rows = [sequence("m0", "P1", "A01", "IGH", "k1", "H"),
            sequence("m1", "P1", "A01", "IGK", "k1", "KL"),
            sequence("m2", "P1", "C5", "IGH", "k2", "H")]
    rows[1]["mixedPositions"] = 3
    seqs = [{"id": "m0", "meanQuality": 41.5, "length": 380},
            {"id": "m1", "meanQuality": 38.0, "length": 350},
            {"id": "m2", "meanQuality": 22.0, "length": 120}]
    verdicts = [{"plate": "P1", "well": "A01", "verdict": "Passed", "reason": ""},
                {"plate": "P1", "well": "C5", "verdict": "Failed", "reason": "Missing chain"},
                {"plate": "P1", "well": "odd", "verdict": "Failed", "reason": "Low read quality"}]
    prop = {"name": "Titer", "type": "Double", "values": {"P1\u0000A01": "120"}}
    out = os.path.join(tempfile.mkdtemp(), "wells.tsv")
    write_wells(out, verdicts, rows, seqs, [prop])
    table = list(_csv.DictReader(open(out), delimiter="\t"))
    check("a full 96-well plate", len(table), 96)
    by = {(r["row"], r["column"]): r for r in table}
    a1 = by[("A", "1")]
    check("the well's verdict", a1["verdict"], "Passed")
    check("heavy values", (a1["heavy_meanQuality"], a1["heavy_length"]), ("41.5", "380"))
    check("light values", (a1["light_meanQuality"], a1["light_mixedPositions"]), ("38.0", "3"))
    check("the property", a1["prop_0"], "120")
    check("one chain only", (by[("C", "5")]["heavy_length"], by[("C", "5")]["light_length"]), ("120", ""))
    check("an empty well", (by[("H", "12")]["verdict"], by[("H", "12")]["heavy_length"]), ("No file", ""))


def test_a_wrong_label_is_caught_on_a_heavy_only_plate():
    from annotate import pair_up
    rows = [sequence("m0", "P1", "A1", "IGH", "k1", "H"),
            sequence("m1", "P1", "B1", "IGH", "k2", "KL")]
    unpaired, mismatched = pair_up(rows, True)
    check("nothing to pair", rows[0]["pairStatus"], "Single domain")
    check("the light chain is flagged", rows[1].get("chainMismatch"), True)
    check("and listed", len(mismatched), 1)


def test_only_the_sides_the_sequences_show_are_kept():
    from annotate import sides_found
    heavy = sequence("m0", "P1", "A1", "IGH", "k1", "H")
    light = sequence("m1", "P1", "A1", "IGL", "k1", "KL")
    check("heavy only", sides_found([heavy]), ["heavy"])
    check("light only", sides_found([light]), ["light"])
    check("both, heavy first", sides_found([light, heavy]), ["heavy", "light"])
    # A label says nothing about what the sequence is.
    check("only what was numbered counts", sides_found([heavy, sequence("m2", "P1", "A2", "IGL", "k2", "")]),
          ["heavy"])
    check("nothing numbered keeps both", sides_found([]), ["heavy", "light"])


def test_two_chains_of_one_well_pair():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1", "H"),
            sequence("m1", "Plate1", "A1", "IGL", "k1", "KL")]
    unpaired, mismatched = pair_up(rows, True)
    check("heavy paired", rows[0]["pairStatus"], "Paired")
    check("points at the light", rows[0]["pairedWith"], "Plate1|A1|IGL")
    check("light points back", rows[1]["pairedWith"], "Plate1|A1|IGH")
    check("nothing unpaired", unpaired, [])
    check("no mismatch", mismatched, [])


def test_a_lone_chain_is_unpaired_not_dropped():
    """A2 has both chains, so the set pairs; A1's light chain never arrived."""
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1", "H"),
            sequence("m1", "Plate1", "A2", "IGH", "k2", "H"),
            sequence("m2", "Plate1", "A2", "IGL", "k2", "KL")]
    unpaired, _ = pair_up(rows, True)
    check("status", rows[0]["pairStatus"], "Unpaired")
    check("the complete well pairs", rows[1]["pairStatus"], "Paired")
    check("listed", unpaired, ["Plate1 A1 IGH"])


def test_two_of_the_same_chain_are_ambiguous_not_guessed():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1", "H"),
            sequence("m1", "Plate1", "A1", "IGH", "k1", "H"),
            sequence("m2", "Plate1", "A2", "IGL", "k2", "KL")]
    unpaired, _ = pair_up(rows, True)
    check("first", rows[0]["pairStatus"], "Ambiguous")
    check("second", rows[1]["pairStatus"], "Ambiguous")
    check("two of them listed", len([u for u in unpaired if u.endswith("IGH")]), 2)


def test_a_set_that_names_no_chain_passes_through_whole():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "", "k1", "H"),
            sequence("m1", "Plate1", "A2", "", "k2", "H")]
    unpaired, _ = pair_up(rows, False)
    check("single domain", [r["pairStatus"] for r in rows],
          ["Single domain", "Single domain"])
    check("nothing to report", unpaired, [])


def test_a_failed_primer_does_not_make_a_clean_well_ambiguous():
    """Every primer is fired at every well, so a file that yielded nothing is a
    failed attempt rather than a third chain."""
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IgG", "k1", "H"),
            sequence("m1", "Plate1", "A1", "Kappa", "k1", "KL"),
            sequence("m2", "Plate1", "A1", "Lambda", "k1")]  # no sequence
    unpaired, _ = pair_up(rows, True)
    check("heavy paired", rows[0]["pairStatus"], "Paired")
    check("kappa paired", rows[1]["pairStatus"], "Paired")
    check("lambda is a failed read", rows[2]["pairStatus"], "No sequence")
    check("nothing reported", unpaired, [])


def test_two_light_chains_that_both_sequenced_stay_ambiguous():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IgG", "k1", "H"),
            sequence("m1", "Plate1", "A1", "Kappa", "k1", "KL"),
            sequence("m2", "Plate1", "A1", "Lambda", "k1", "KL")]
    unpaired, _ = pair_up(rows, True)
    check("all three ambiguous", [r["pairStatus"] for r in rows],
          ["Ambiguous"] * 3)
    check("all three listed", len(unpaired), 3)


def test_a_set_naming_one_chain_is_not_ninety_six_failures():
    """A heavy-only plate declares a chain but holds no pairs to make."""
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IgG", "k1", "H"),
            sequence("m1", "Plate1", "A2", "IgG", "k2", "H")]
    unpaired, _ = pair_up(rows, True)
    check("single domain", [r["pairStatus"] for r in rows],
          ["Single domain", "Single domain"])
    check("nothing reported", unpaired, [])


def test_a_label_the_sequence_contradicts_is_flagged():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1", "KL"),
            sequence("m1", "Plate1", "A1", "IGL", "k1", "KL")]
    _, mismatched = pair_up(rows, True)
    check("one flagged", len(mismatched), 1)
    check("the heavy one", rows[0].get("chainMismatch"), True)
    check("the light one is fine", rows[1].get("chainMismatch"), None)


def test_a_label_nothing_can_read_is_not_a_contradiction():
    from annotate import pair_up
    rows = [sequence("m0", "Plate1", "A1", "IgG", "k1", "H")]
    _, mismatched = pair_up(rows, True)
    check("no mismatch from an unread label", mismatched, [])


def test_every_chain_word_the_pattern_reads_has_a_class():
    import re
    from annotate import DECLARED_CLASS
    source = (pathlib.Path(__file__).resolve().parent.parent / "model" / "src" /
              "path_pattern.ts").read_text()
    block = source.split("const CHAIN_WORDS = [", 1)[1].split("];", 1)[0]
    words = re.findall(r'"([^"]+)"', block)
    check("the list was found", len(words) > 10, True)
    check("words without a class", [w for w in words if w.lower() not in DECLARED_CLASS], [])


def test_the_detected_chain_prefers_mixcr_where_it_agrees():
    from annotate import detected_chain
    check("MiXCR names the locus", detected_chain({"observedChain": "KL", "mixcrChains": "IGL"}), "IGL")
    check("no MiXCR hit and no ANARCI type", detected_chain({"observedChain": "KL"}), "IGK/IGL")
    check("ANARCI calls lambda without MiXCR",
          detected_chain({"observedChain": "KL", "anarciChainType": "L"}), "IGL")
    check("ANARCI calls kappa without MiXCR",
          detected_chain({"observedChain": "KL", "anarciChainType": "K"}), "IGK")
    check("MiXCR locus wins over the ANARCI type",
          detected_chain({"observedChain": "KL", "mixcrChains": "IGL", "anarciChainType": "K"}), "IGL")
    check("MiXCR disagrees with ANARCI", detected_chain({"observedChain": "H", "mixcrChains": "IGK"}), "IGH")
    check("nothing numbered", detected_chain({"mixcrChains": "IGH"}), "")


def test_a_clone_key_is_the_mixcr_hash_of_its_chains():
    import base64, hashlib, re
    from annotate import clone_key
    pairing = {"heavy": {"nt": {"VDJRegion": "CAGGTG"}}, "light": {"nt": {"VDJRegion": "GACATC"}}}
    digest = hashlib.sha256(b"CAGGTG#GACATC").digest()
    want = re.sub(r"[^a-zA-Z0-9]", "", base64.b64encode(digest).decode())[:21]
    check("sha256 of heavy#light, 120 bits", clone_key(pairing), want)
    check("21 letters and digits", bool(re.fullmatch(r"[A-Za-z0-9]{21}", want)), True)
    other_well = {"plate": "P2", "well": "H12", **pairing}
    check("the well does not change it", clone_key(other_well), want)
    heavy_only = {"heavy": {"nt": {"VDJRegion": "CAGGTG"}}, "light": None}
    check("a missing chain is empty", clone_key(heavy_only),
          re.sub(r"[^a-zA-Z0-9]", "", base64.b64encode(hashlib.sha256(b"CAGGTG#").digest()).decode())[:21])


def test_clone_labels_number_a_shared_prefix_in_key_order():
    from annotate import clone_labels
    labels = clone_labels(["ab1cdeZZ", "abcdeYY", "q9rstu"])
    check("digits dropped, five letters, uppercased", labels["q9rstu"], "C-QRSTU")
    check("first in key order", labels["ab1cdeZZ"], "C-ABCDE")
    check("second gets a rank", labels["abcdeYY"], "C-ABCDE-2")


def test_pairing_applies_only_to_a_set_with_two_chain_labels():
    from annotate import pairing_applies
    two = [{"declaredChain": "IGH"}, {"declaredChain": "IGK"}]
    one = [{"declaredChain": "IGH"}, {"declaredChain": "IGH"}]
    check("two labels", pairing_applies(two, True), True)
    check("one label, a heavy-only plate", pairing_applies(one, True), False)
    check("no chain in the pattern", pairing_applies(two, False), False)
    isotypes = [{"declaredChain": "IgG1"}, {"declaredChain": "IgG2"}]
    check("two isotypes are one heavy chain", pairing_applies(isotypes, True), False)


def test_the_pair_table_puts_the_two_chains_on_one_row():
    import csv as _csv
    from annotate import pair_up, write_pairs
    work = tempfile.mkdtemp()
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1", "H"),
            sequence("m1", "Plate1", "A1", "IGL", "k1", "KL"),
            sequence("m2", "Plate1", "A2", "IGH", "k2", "H")]
    for r in rows:
        r["aa"] = {"CDR3": "C" + r["declaredChain"]}
        r["vGene"] = r["declaredChain"] + "V1"
    pair_up(rows, True)
    out = os.path.join(work, "pairs.tsv")
    write_pairs(out, rows, [{"id": r["id"]} for r in rows])
    table = list(_csv.DictReader(open(out), delimiter="\t"))
    check("one row per clone", len(table), 2)
    first = table[0]
    check("paired", first["pairStatus"], "Paired")
    check("heavy side", first["heavy_aa_CDR3"], "CIGH")
    check("light side", first["light_aa_CDR3"], "CIGL")
    check("heavy germline", first["heavy_vGene"], "IGHV1")
    lone = table[1]
    check("a lone chain still gets a row", lone["heavy_aa_CDR3"], "CIGH")
    check("with the other side empty", lone["light_aa_CDR3"], "")


def test_an_ambiguous_well_writes_every_pairing_it_could_be():
    """Two light chains sequenced means two candidate clones, not one with
    the second quietly dropped."""
    import csv as _csv
    from annotate import pair_up, write_pairs
    work = tempfile.mkdtemp()
    rows = [sequence("m0", "Plate1", "A5", "IgG", "k1", "H"),
            sequence("m1", "Plate1", "A5", "Kappa", "k1", "KL"),
            sequence("m2", "Plate1", "A5", "Lambda", "k1", "KL")]
    for r in rows:
        r["aa"] = {"CDR3": "C" + r["declaredChain"]}
    pair_up(rows, True)
    out = os.path.join(work, "pairs.tsv")
    write_pairs(out, rows, [{"id": r["id"]} for r in rows])
    table = list(_csv.DictReader(open(out), delimiter="\t"))
    check("one row per candidate", len(table), 2)
    check("both ambiguous", {r["pairStatus"] for r in table}, {"Ambiguous"})
    check("detected, not taken from the name", {r["light_chain"] for r in table}, {"IGK/IGL"})
    check("both lights present", sorted(r["light_fileChain"] for r in table),
          ["Kappa", "Lambda"])
    check("the heavy is on both", {r["heavy_aa_CDR3"] for r in table}, {"CIgG"})
    check("keys are distinct", len({r["pairId"] for r in table}), 2)


def test_a_pair_with_no_sequence_at_all_is_left_out():
    from annotate import pair_up, write_pairs
    work = tempfile.mkdtemp()
    rows = [sequence("m0", "Plate1", "A1", "IGH", "k1"),
            sequence("m1", "Plate1", "A2", "IGH", "k2", "H"),
            sequence("m2", "Plate1", "A2", "IGL", "k2", "KL")]
    pair_up(rows, True)
    out = os.path.join(work, "pairs.tsv")
    write_pairs(out, rows, [{"id": r["id"]} for r in rows])
    table = open(out).read().splitlines()
    check("only the well that sequenced", len(table) - 1, 1)


def sequence_nt(seq_id, well, chain, observed, nt, aa=None):
    e = sequence(seq_id, "Plate1", well, chain, "k" + well, observed)
    e["nt"] = {"VDJRegion": nt}
    e["aa"] = {"CDR3": aa or nt[:6]}
    return e


def clones_of(rows, properties=()):
    import csv as _csv
    from annotate import pair_up, write_clones
    work = tempfile.mkdtemp()
    pair_up(rows, True)
    out = os.path.join(work, "clones.tsv")
    write_clones(out, rows, [{"id": r["id"]} for r in rows], list(properties))
    return list(_csv.DictReader(open(out), delimiter="\t"))


def test_identical_clones_collapse_and_keep_every_well():
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "A1", "IGL", "KL", "TTTTTTTT"),
            sequence_nt("m2", "B2", "IGH", "H", "ACGTACGT"),
            sequence_nt("m3", "B2", "IGL", "KL", "TTTTTTTT"),
            sequence_nt("m4", "C3", "IGH", "H", "GGGGGGGG"),
            sequence_nt("m5", "C3", "IGL", "KL", "TTTTTTTT")]
    table = clones_of(rows)
    check("three clones, two distinct", len(table), 2)
    biggest = table[0]
    check("seen twice", biggest["wellCount"], "2")
    check("both wells listed", biggest["wells"], "Plate1 A1, Plate1 B2")


def test_one_chain_differing_makes_a_different_clone():
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "A1", "IGL", "KL", "TTTTTTTT"),
            sequence_nt("m2", "B2", "IGH", "H", "ACGTACGT"),
            sequence_nt("m3", "B2", "IGL", "KL", "TTTTTTTA")]
    table = clones_of(rows)
    check("exact identity, nothing looser", len(table), 2)
    check("neither is collapsed", sorted(r["wellCount"] for r in table), ["1", "1"])


def sequence_aa(seq_id, well, chain, observed, aa):
    """An amino-acid sequence: a numbered protein with no nucleotide at all."""
    e = sequence(seq_id, "Plate1", well, chain, "k" + well, observed)
    e["aa"] = {"VDJRegion": aa, "CDR3": aa[:6]}
    return e


def clones_of_aa(rows, properties=()):
    import csv as _csv
    from annotate import pair_up, write_clones
    work = tempfile.mkdtemp()
    pair_up(rows, True)
    out = os.path.join(work, "clones.tsv")
    write_clones(out, rows, [{"id": r["id"]} for r in rows], list(properties), amino_acid=True)
    return list(_csv.DictReader(open(out), delimiter="\t"))


def test_variant_key_uses_amino_acid_when_asked():
    from annotate import variant_key_of
    pairing = {"heavy": {"aa": {"VDJRegion": "QVQLVE"}}, "light": {"aa": {"VDJRegion": "DIQMTQ"}}}
    check("the nt alphabet sees no nucleotide", variant_key_of(pairing), None)
    check("the aa alphabet keys on the protein", variant_key_of(pairing, True), "QVQLVE\x00DIQMTQ")


def test_amino_acid_clones_collapse_on_the_protein():
    rows = [sequence_aa("m0", "A1", "IGH", "H", "QVQLVESGGG"),
            sequence_aa("m1", "A1", "IGL", "KL", "DIQMTQSPSS"),
            sequence_aa("m2", "B2", "IGH", "H", "QVQLVESGGG"),
            sequence_aa("m3", "B2", "IGL", "KL", "DIQMTQSPSS"),
            sequence_aa("m4", "C3", "IGH", "H", "EVQLVESGGG"),
            sequence_aa("m5", "C3", "IGL", "KL", "DIQMTQSPSS")]
    table = clones_of_aa(rows)
    check("two distinct clones on amino acid", len(table), 2)
    check("the shared protein is seen twice", table[0]["wellCount"], "2")
    check("both wells listed", table[0]["wells"], "Plate1 A1, Plate1 B2")


def test_amino_acid_collapse_leaves_the_nucleotide_path_alone():
    # The same shape with nucleotide collapses on nucleotide by default: the aa
    # switch is off, so nothing about the trace/FASTA-nt flow changes.
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "A1", "IGL", "KL", "TTTTTTTT"),
            sequence_nt("m2", "B2", "IGH", "H", "ACGTACGT"),
            sequence_nt("m3", "B2", "IGL", "KL", "TTTTTTTT")]
    table = clones_of(rows)
    check("one clone, both wells", len(table), 1)
    check("seen twice", table[0]["wellCount"], "2")


def test_wells_that_disagree_on_a_reading_are_marked():
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B2", "IGH", "H", "ACGTACGT")]
    prop = {"name": "elisa", "type": "Double",
            "values": {"Plate1\u0000A1": "2.5", "Plate1\u0000B2": "0.1"}}
    table = clones_of(rows, [prop])
    row = table[0]
    check("value is the mean", row["prop_0_value"], "1.3")
    check("both values kept", row["prop_0_values"], "Plate1 A1: 2.5, Plate1 B2: 0.1")
    check("disagreement marked", row["prop_0_disagrees"], "yes")
    check("max", row["prop_0_max"], "2.5")
    check("min", row["prop_0_min"], "0.1")
    check("mean", row["prop_0_mean"], "1.3")


def test_wells_that_agree_carry_no_mark():
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B2", "IGH", "H", "ACGTACGT")]
    prop = {"name": "elisa", "type": "Double",
            "values": {"Plate1\u0000A1": "2.5", "Plate1\u0000B2": "2.5"}}
    row = clones_of(rows, [prop])[0]
    check("value is the agreed reading", row["prop_0_value"], "2.5")
    check("no mark", row["prop_0_disagrees"], "")
    check("still summarised", row["prop_0_max"], "2.5")


def test_a_label_gets_no_arithmetic():
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B2", "IGH", "H", "ACGTACGT")]
    prop = {"name": "note", "type": "String",
            "values": {"Plate1\u0000A1": "hit", "Plate1\u0000B2": "weak"}}
    row = clones_of(rows, [prop])[0]
    check("value joins the distinct labels", row["prop_0_value"], "hit / weak")
    check("values kept as they stand", row["prop_0_values"], "Plate1 A1: hit, Plate1 B2: weak")
    check("disagreement marked", row["prop_0_disagrees"], "yes")
    check("a label gets no summary columns", "prop_0_max" in row, False)


def test_properties_join_whichever_key_the_sheet_used():
    # The lookup tries plate+well, then the id alone, so it finds a value whichever
    # form the sheet wrote.
    import csv as _csv
    from annotate import pair_up, write_clones

    def value_of(rows, prop):
        work = tempfile.mkdtemp()
        pair_up(rows, True)
        out = os.path.join(work, "clones.tsv")
        write_clones(out, rows, [{"id": r["id"]} for r in rows], [prop])
        return list(_csv.DictReader(open(out), delimiter="\t"))[0]["prop_0_value"]

    # A combined set stamps the source file as the "plate"; the sheet keys on the
    # id alone. The join must ignore the file.
    combined = [sequence_nt("m0", "cloneX", "IGH", "H", "ACGTACGT")]
    combined[0]["plate"] = "combined.fasta"
    check("id-only sheet joins past the file label",
          value_of(combined, {"name": "e", "type": "Double", "values": {"cloneX": "2.5"}}), "2.5")

    # A real plate/well set: the sheet keys on plate and well together.
    pw = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT")]  # sequence_nt sets plate Plate1
    check("plate-and-well sheet still joins",
          value_of(pw, {"name": "e", "type": "Double", "values": {"Plate1\u0000A1": "3.5"}}), "3.5")


def test_abundance_counts_wells_per_plate():
    import csv as _csv
    from annotate import pair_up, write_abundance
    work = tempfile.mkdtemp()
    # one variant in two wells of Plate1 and one of Plate2, and a second variant
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B2", "IGH", "H", "ACGTACGT"),
            sequence_nt("m2", "C3", "IGH", "H", "GGGGGGGG")]
    rows[1]["plate"] = "Plate2"
    pair_up(rows, True)
    out = os.path.join(work, "abundance.tsv")
    write_abundance(out, rows)
    table = list(_csv.DictReader(open(out), delimiter="\t"))
    by = {(r["sampleId"], r["variantKey"]): r["wellCount"] for r in table}
    shared = [k for k in by if by[k] == "1" and k[0] == "Plate2"]
    check("a plate per row, not one total", len(table), 3)
    check("the plate is the sample", sorted({k[0] for k in by}), ["Plate1", "Plate2"])
    check("the split variant appears on both", len({k[1] for k in by}), 2)
    check("Plate2 saw it once", len(shared), 1)


def test_a_stop_codon_is_found_in_its_region():
    from annotate import stop_region
    entry = {"nt": {"FR3": "GCTGCT", "CDR3": "GCTTAGGCT", "FR4": "TGGGGC"}}
    check("stop in CDR3", stop_region(entry), "CDR3")
    check("clean domain", stop_region({"nt": {"CDR3": "GCTGCT"}}), "")
    check("residues where no nucleotide", stop_region({"aa": {"FR2": "AW*G"}}), "FR2")


def test_a_domain_needs_cdr3_and_fr4():
    from annotate import domain_complete
    check("whole", domain_complete({"aa": {"CDR3": "CAR", "FR4": "WGQG"}}), True)
    check("stops before FR4", domain_complete({"aa": {"CDR3": "CAR", "FR4": ""}}), False)
    check("stops before CDR3", domain_complete({"aa": {"FR3": "YYC"}}), False)


def test_region_status_flags_a_clipped_framework():
    from annotate import region_status
    whole = {"status": "Annotated",
             "aa": {"FR1": "EVQLVESGGGLVQPGGSLRLSCAAS", "FR4": "WGQGTLVTVSS"}}
    check("whole domain", region_status(whole), "Annotated")
    clipped_fr4 = {"status": "Annotated",
                   "aa": {"FR1": "EVQLVESGGGLVQPGGSLRLSCAAS", "FR4": "WGQ"}}
    check("stops inside FR4", region_status(clipped_fr4), "Truncated")
    clipped_fr1 = {"status": "Annotated",
                   "aa": {"FR1": "SCAAS", "FR4": "WGQGTLVTVSS"}}
    check("starts inside FR1", region_status(clipped_fr1), "Truncated")
    check("no domain keeps its status", region_status({"status": "Failed", "aa": {}}), "Failed")


def reverse(bases):
    return bases.translate(str.maketrans("ACGT", "TGCA"))[::-1]


def test_mixed_positions_count_only_where_every_read_agrees():
    from annotate import mixed_positions
    cdr3 = "TGTGCGAGAGATTAC"
    forward = {"bases": "AAAA" + cdr3 + "CCCC", "mixed": [0, 4, 6, 10]}
    check("one read, CDR3 positions only", mixed_positions(cdr3, [forward]), 3)

    # The reverse read holds CDR3 reverse-complemented, so its index
    # last - (at + i) is CDR3 position i. Mixed at CDR3 positions 0 and 6.
    bases = "GG" + reverse(cdr3) + "TTTTT"
    last = len(bases) - 1
    at = reverse(bases).find(cdr3)
    back = {"bases": bases, "mixed": [last - (at + 0), last - (at + 6)]}
    check("reverse read alone", mixed_positions(cdr3, [back]), 2)
    check("both reads: the intersection", mixed_positions(cdr3, [forward, back]), 2)


def test_mixed_is_not_assessed_without_a_read_showing_cdr3():
    from annotate import mixed_positions
    check("no reads", mixed_positions("TGTGCG", []), None)
    check("CDR3 not in the read", mixed_positions("TGTGCG", [{"bases": "AAAAAA", "mixed": [1]}]),
          None)
    check("no CDR3", mixed_positions("", [{"bases": "AAAAAA", "mixed": [1]}]), None)


def test_double_peaks_across_the_domain_flag_mixed_with_a_clean_cdr3():
    from annotate import chain_reasons, DOMAIN_MIXED_LIMIT
    over = described("m0", "P1", "A1", "IGH", "H",
                     mixedPositions=0, mixedPositionsDomain=DOMAIN_MIXED_LIMIT + 1)
    check("mixed along the framework, clean CDR3", "Mixed sequence" in chain_reasons(over)[1], True)
    at = described("m1", "P1", "A1", "IGH", "H",
                   mixedPositions=0, mixedPositionsDomain=DOMAIN_MIXED_LIMIT)
    check("at the domain limit is fine", "Mixed sequence" in chain_reasons(at)[1], False)


def described(seq_id, plate, well, chain, observed, **extra):
    e = sequence(seq_id, plate, well, chain, plate + well, observed)
    e.update({"status": "Annotated", "domainComplete": True, "stopRegion": ""})
    e.update(extra)
    return e


def verdicts_of(rows, sources=None):
    from annotate import well_verdicts
    sequences = [{"id": r["id"], "source": (sources or {}).get(r["id"], "merged")} for r in rows]
    return {(v["plate"], v["well"]): v for v in well_verdicts(rows, sequences)}


def test_a_well_without_germline_is_good():
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Single domain")]
    v = verdicts_of(rows)[("P1", "A1")]
    check("no vGene, still good", (v["verdict"], v["reason"]), ("Passed", "Passed"))


def test_a_well_whose_reads_all_died_failed_for_that_reason():
    rows = [sequence("m0", "P1", "A1", "IGH", "k"), sequence("m1", "P1", "A1", "IGL", "k")]
    for r in rows:
        r["status"] = "Failed"
    v = verdicts_of(rows, {"m0": "none", "m1": "none"})[("P1", "A1")]
    check("no usable read", (v["verdict"], v["reason"]), ("Failed", "Low read quality"))

    v = verdicts_of(rows, {"m0": "none", "m1": "merged"})[("P1", "A1")]
    check("a read nobody could number", v["reason"], "Annotation failed")


def test_the_worst_chain_decides_and_failure_outranks_a_look():
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Paired", mixedPositions=9),
            described("m1", "P1", "A1", "IGK", "KL", pairStatus="Paired", stopRegion="CDR3")]
    v = verdicts_of(rows)[("P1", "A1")]
    check("failed", v["verdict"], "Failed")
    check("not productive first", v["reasons"], ["Non productive", "Mixed sequence"])
    check("split by kind", (v["failedReasons"], v["warningReasons"]),
          (["Non productive"], ["Mixed sequence"]))


def test_reasons_that_need_a_look():
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Ambiguous"),
            described("m1", "P1", "B1", "IGH", "H", pairStatus="Paired", mixedPositions=6),
            described("m2", "P1", "C1", "IGH", "H", pairStatus="Paired", mixedPositions=5),
            described("m3", "P1", "D1", "IGH", "KL", pairStatus="Paired", chainMismatch=True)]
    v = verdicts_of(rows)
    check("ambiguous", v[("P1", "A1")]["reason"], "Ambiguous pairing")
    check("over the limit", v[("P1", "B1")]["reason"], "Mixed sequence")
    check("at the limit is fine", v[("P1", "C1")]["verdict"], "Passed")
    check("label disagrees", v[("P1", "D1")]["reason"], "Chain label disagrees")
    check("all need a look", sorted(x["verdict"] for x in v.values()),
          ["Passed", "Warning", "Warning", "Warning"])


def test_a_missing_chain_fails_and_a_failed_primer_does_not():
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Unpaired"),
            described("m1", "P1", "B1", "IGH", "H", pairStatus="Paired"),
            described("m2", "P1", "B1", "IGK", "KL", pairStatus="Paired"),
            sequence("m3", "P1", "B1", "IGL", "P1B1")]
    rows[3].update({"status": "Failed", "pairStatus": "No sequence"})
    v = verdicts_of(rows, {"m3": "none"})
    check("missing chain", v[("P1", "A1")]["reason"], "Missing chain")
    check("lambda never came, kappa did", v[("P1", "B1")]["verdict"], "Passed")


def test_a_chain_that_read_but_was_not_numbered_is_not_described():
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Unpaired"),
            sequence("m1", "P1", "A1", "IGL", "P1A1")]
    rows[1].update({"status": "Failed", "pairStatus": "No sequence"})
    v = verdicts_of(rows, {"m1": "forward"})[("P1", "A1")]
    check("the sequenced chain is named first", v["reasons"], ["Annotation failed", "Missing chain"])


def test_an_unnumbered_read_on_a_covered_side_does_not_fail_the_well():
    # Three files per well (heavy, kappa, lambda): the empty light that read but
    # numbered nothing, beside a clean heavy+light pair, must not fail the well.
    rows = [described("m0", "P1", "A1", "IGH", "H", pairStatus="Paired"),
            described("m1", "P1", "A1", "IGL", "KL", pairStatus="Paired"),
            sequence("m2", "P1", "A1", "IGK", "P1A1")]
    rows[2].update({"status": "Failed", "pairStatus": "No sequence"})
    v = verdicts_of(rows, {"m2": "forward"})[("P1", "A1")]
    check("the redundant light does not fail a paired well", v["verdict"], "Passed")

    # But an unnumbered read on a side nothing else covers still fails the well.
    rows[0]["pairStatus"] = "Unpaired"
    rows[1] = sequence("m1", "P1", "A1", "IGL", "P1A1")
    rows[1].update({"status": "Failed", "pairStatus": "No sequence"})
    v = verdicts_of(rows, {"m1": "forward", "m2": "forward"})[("P1", "A1")]
    check("no light numbered, the well still fails", v["reason"], "Annotation failed")


def test_incomplete_comes_before_a_stop_it_also_has():
    from annotate import chain_reasons
    entry = described("m0", "P1", "A1", "IGH", "H", domainComplete=False, stopRegion="FR3")
    check("incomplete", chain_reasons(entry)[0], {"Incomplete domain"})


def test_plate_rows_add_up_and_name_their_main_problem():
    from annotate import plate_summary
    verdicts = [
        {"plate": "P1", "well": "A1", "verdict": "Passed", "reason": ""},
        {"plate": "P1", "well": "B1", "verdict": "Failed", "reason": "Low read quality"},
        {"plate": "P1", "well": "C1", "verdict": "Failed", "reason": "Low read quality"},
        {"plate": "P1", "well": "D1", "verdict": "Failed", "reason": "Non productive"},
        {"plate": "P1", "well": "E1", "verdict": "Warning", "reason": "Mixed sequence"},
        {"plate": "", "well": "x", "verdict": "Warning", "reason": "Mixed sequence"},
    ]
    plates, total = plate_summary(verdicts, [])
    p1 = plates[1]
    check("plates sorted, the unnamed one labelled", [p["plate"] for p in plates],
          ["No plate", "P1"])
    check("counts", (p1["wells"], p1["passed"], p1["warning"], p1["failed"]), (5, 1, 1, 3))
    check("share", p1["passedShare"], 0.2)
    check("most common failure", p1["mainProblem"], "Low read quality (2)")
    check("only looks: the commonest look", plates[0]["mainProblem"], "Mixed sequence (1)")
    check("total", (total["plates"], total["wells"], total["passed"]), (2, 6, 1))


def test_unique_antibodies_skip_failed_wells_and_dedupe_across_plates():
    from annotate import plate_summary
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m2", "C1", "IGH", "H", "GGGGGGGG"),
            sequence_nt("m3", "D1", "IGH", "H", "TTTTTTTT")]
    rows[1]["plate"] = "Plate2"
    verdicts = [
        {"plate": "Plate1", "well": "A1", "verdict": "Passed", "reason": ""},
        {"plate": "Plate2", "well": "B1", "verdict": "Passed", "reason": ""},
        {"plate": "Plate1", "well": "C1", "verdict": "Warning", "reason": "Mixed sequence"},
        {"plate": "Plate1", "well": "D1", "verdict": "Failed", "reason": "Non productive"},
    ]
    plates, total = plate_summary(verdicts, rows)
    by = {p["plate"]: p["uniqueAntibodies"] for p in plates}
    check("per plate, failed left out", by, {"Plate1": 2, "Plate2": 1})
    check("shared variant counted once in total", total["uniqueAntibodies"], 2)


def test_the_plate_row_counts_chains_reads_merges_and_repeats():
    from annotate import plate_summary
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGT"),
            sequence_nt("m1", "A1", "IGK", "KL", "GGGG"),
            sequence_nt("m2", "B1", "IGH", "H", "ACGT"),
            sequence_nt("m3", "B1", "IGK", "KL", "GGGG"),
            sequence_nt("m4", "C1", "IGH", "H", "TTTT")]
    for r in rows:
        r.update(status="Annotated", domainComplete=True)
    rows[3]["mixedPositions"] = 9
    verdicts = [{"plate": "Plate1", "well": w, "verdict": v, "reason": r}
                for w, v, r in (("A1", "Passed", ""), ("B1", "Warning", "Mixed sequence"),
                                ("C1", "Failed", "Missing chain"))]
    seqs = [{"id": "m%d" % i, "plate": "Plate1", "source": src}
            for i, src in enumerate(["merged", "merged", "forward", "merged", "none"])]
    files = [{"path": "f%d" % i, "plate": "Plate1", "kept": i < 3} for i in range(4)]
    plates, total = plate_summary(verdicts, rows, seqs, files)
    row = plates[0]
    check("heavy clean in all three", row["heavyPassed"], 3)
    check("light clean in A1 only", row["lightPassed"], 1)
    check("3 of 4 files kept", row["usableReadsShare"], 0.75)
    check("3 of 4 sequences merged", row["mergedShare"], 0.75)
    check("A1 and B1 hold the same antibody", row["redundantShare"], 1.0)
    check("the total has them too", total["redundantShare"], 1.0)


def test_a_well_with_two_identical_candidates_counts_once():
    import csv as _csv
    from annotate import write_abundance, write_clones
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGT"),
            sequence_nt("m1", "A1", "IGK", "KL", "GGGG"),
            sequence_nt("m2", "A1", "IGK", "KL", "GGGG"),
            sequence_nt("m3", "B1", "IGH", "H", "ACGT"),
            sequence_nt("m4", "B1", "IGK", "KL", "GGGG")]
    prop = {"name": "Titer", "type": "Double",
            "values": {"Plate1\u0000A1": "120", "Plate1\u0000C1": "7"}}
    work = tempfile.mkdtemp()
    write_clones(os.path.join(work, "clones.tsv"), rows, [{"id": r["id"]} for r in rows], [prop])
    clone = list(_csv.DictReader(open(os.path.join(work, "clones.tsv")), delimiter="\t"))[0]
    check("each well once", (clone["wells"], clone["wellCount"]), ("Plate1 A1, Plate1 B1", "2"))
    check("value is the measured well", clone["prop_0_value"], "120.0")
    check("B1 was not measured and shows so", clone["prop_0_values"], "Plate1 A1: 120")
    write_abundance(os.path.join(work, "abundance.tsv"), rows)
    ab = list(_csv.DictReader(open(os.path.join(work, "abundance.tsv")), delimiter="\t"))
    check("abundance counts wells", ab[0]["wellCount"], "2")


def test_trace_reads_name_one_read_per_variant_and_chain():
    import csv as _csv
    from annotate import write_clones, write_trace_reads
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGT"),
            sequence_nt("m1", "A1", "IGK", "KL", "GGGG"),
            sequence_nt("m3", "B1", "IGH", "H", "ACGT"),
            sequence_nt("m4", "B1", "IGK", "KL", "GGGG")]
    sequences = [{"id": "m0", "reads": ["A1_H_F.ab1", "A1_H_R.ab1"]},
                 {"id": "m1", "reads": ["A1_K_F.ab1"]},
                 {"id": "m3", "reads": ["B1_H_F.ab1"]},
                 {"id": "m4", "reads": ["B1_K_F.ab1"]}]
    reads = [{"path": "A1_H_F.ab1", "usableLength": 300},
             {"path": "A1_H_R.ab1", "usableLength": 420}]
    work = tempfile.mkdtemp()
    write_clones(os.path.join(work, "clones.tsv"), rows, sequences, [])
    write_trace_reads(os.path.join(work, "trace_reads.tsv"), rows, sequences, reads)
    clone = list(_csv.DictReader(open(os.path.join(work, "clones.tsv")), delimiter="\t"))[0]
    got = list(_csv.DictReader(open(os.path.join(work, "trace_reads.tsv")), delimiter="\t"))
    check("one row per chain of the one clone", [(r["variantKey"], r["chain"]) for r in got],
          [(clone["variantKey"], "A"), (clone["variantKey"], "B")])
    check("the first well, its longer read", [r["path"] for r in got],
          ["A1_H_R.ab1", "A1_K_F.ab1"])


def test_the_export_keeps_only_the_accepted_wells():
    import csv as _csv
    from annotate import accepted_wells, pair_up, write_abundance, write_clones
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m2", "C1", "IGH", "H", "GGGGGGGG"),
            sequence_nt("m3", "D1", "IGH", "H", "TTTTTTTT")]
    pair_up(rows, True)
    verdicts = [
        {"plate": "Plate1", "well": "A1", "verdict": "Passed"},
        {"plate": "Plate1", "well": "B1", "verdict": "Failed"},
        {"plate": "Plate1", "well": "C1", "verdict": "Warning"},
        {"plate": "Plate1", "well": "D1", "verdict": "Failed"},
    ]

    def exported(export):
        work = tempfile.mkdtemp()
        accepted = accepted_wells(verdicts, export)
        variants = os.path.join(work, "clones.tsv")
        abundance = os.path.join(work, "abundance.tsv")
        write_clones(variants, rows, [{"id": r["id"]} for r in rows], [], None, accepted)
        write_abundance(abundance, rows, accepted)
        table = list(_csv.DictReader(open(variants), delimiter="\t"))
        counts = [r["wellCount"] for r in _csv.DictReader(open(abundance), delimiter="\t")]
        return sorted((r["wells"], r["wellCount"]) for r in table), sorted(counts)

    check("good only, the failed twin not counted", exported("passed"),
          ([("Plate1 A1", "1")], ["1"]))
    check("good and a look", exported("passedAndWarning"),
          ([("Plate1 A1", "1"), ("Plate1 C1", "1")], ["1", "1"]))
    check("everything", exported("all"),
          ([("Plate1 A1, Plate1 B1", "2"), ("Plate1 C1", "1"), ("Plate1 D1", "1")],
           ["1", "1", "2"]))


def test_a_clone_carries_the_verdict_of_its_best_well():
    import csv as _csv
    from annotate import pair_up, write_clones
    rows = [sequence_nt("m0", "A1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m1", "B1", "IGH", "H", "ACGTACGT"),
            sequence_nt("m2", "C1", "IGH", "H", "GGGGGGGG")]
    pair_up(rows, True)
    verdicts = [
        {"plate": "Plate1", "well": "A1", "verdict": "Failed", "reason": "Non productive"},
        {"plate": "Plate1", "well": "B1", "verdict": "Warning", "reason": "Mixed sequence"},
        {"plate": "Plate1", "well": "C1", "verdict": "Failed", "reason": "Incomplete domain"},
    ]
    out = os.path.join(tempfile.mkdtemp(), "clones.tsv")
    write_clones(out, rows, [{"id": r["id"]} for r in rows], [], None, None, verdicts)
    table = {r["wells"]: (r["qcVerdict"], r["qcReason"])
             for r in _csv.DictReader(open(out), delimiter="\t")}
    check("the better well vouches", table["Plate1 A1, Plate1 B1"],
          ("Warning", "Mixed sequence"))
    check("a lone failed well", table["Plate1 C1"], ("Failed", "Incomplete domain"))


def test_every_reason_is_explained_in_priority_order():
    from annotate import (CLASS_UNCLEAR, WARNING_REASONS, FAILED_REASONS, MANY_READS_ONLY,
                          MIXED_LIMIT, reason_help)
    help_ = reason_help(receptor="TCRAB")
    check("alpha and delta are a T-cell matter",
          CLASS_UNCLEAR in [h["label"] for h in reason_help()], False)
    check("one entry per reason", [h["label"] for h in help_],
          [r for r in FAILED_REASONS + WARNING_REASONS if r not in MANY_READS_ONLY])
    check("none left empty", all(h["help"] for h in help_), True)
    mixed = [h for h in help_ if h["label"] == "Mixed sequence"][0]
    check("the limit in the text is the one in force", str(MIXED_LIMIT) in mixed["help"], True)
    check("kind travels with it", mixed["verdict"], "Warning")


def test_the_cli_writes_the_plate_table_and_the_verdicts():
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        {"id": "m0", "plate": "Plate1", "well": "A1", "chain": "IGH", "source": "merged"},
        {"id": "m1", "plate": "Plate1", "well": "A2", "chain": "IGH", "source": "none"},
    ]}, open(report, "w"))
    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, [("m0|0", "120.0")])
    plates_tsv = os.path.join(work, "plates.tsv")
    result = run_annotate(work, report, ["--csv_h", csv_h, "--out_plates_tsv", plates_tsv])

    check("one verdict per well", [(w["well"], w["verdict"]) for w in result["wells"]],
          [("A1", "Passed"), ("A2", "Failed")])
    check("total in the report", (result["total"]["wells"], result["total"]["passed"]), (2, 1))
    check("reasons explained in the report", len(result["reasonHelp"]), 9)
    check("a heavy-only set reports one side", result["sides"], ["heavy"])
    table = list(csv.DictReader(open(plates_tsv), delimiter="\t"))
    check("one plate row", [(r["plate"], r["wells"], r["failed"]) for r in table],
          [("Plate1", "2", "1")])
    check("the dead well is the problem", table[0]["mainProblem"], "Low read quality (1)")


# ANARCI's numbering of one record: labels, residues, score, start, chain type.
def domain(score, start=0, chain="H"):
    return (*numbered(1, 130), score, start, chain)


def test_an_alpha_beta_run_reads_a_delta_call_as_alpha():
    from receptors import split_buckets
    own, other = split_buckets(
        {"H": {"h|0": domain(90.0)}, "B": {"b|0": domain(150.0)},
         "A": {"x|0": domain(100.0), "y|0": domain(140.0)},
         "D": {"x|0": domain(130.0), "y|0": domain(120.0), "z|0": domain(110.0)}}, "TCRAB")
    check("beta and alpha are the run's classes", sorted(own), ["A", "B"])
    check("the better of the two calls wins",
          {r: f[2] for r, f in own["A"].items()}, {"x|0": 130.0, "y|0": 140.0, "z|0": 110.0})
    check("the antibody chain is left over", other, {"H": {"h|0": domain(90.0)}})


def test_a_gamma_delta_run_reads_an_alpha_call_as_delta():
    from receptors import split_buckets
    own, other = split_buckets({"A": {"x|0": domain(100.0)}, "G": {"g|0": domain(90.0)}}, "TCRGD")
    check("classes", (list(own["D"]), list(own["G"])), (["x|0"], ["g|0"]))
    check("nothing left over", other, {})


def test_an_antibody_run_keeps_only_its_own_classes():
    from receptors import split_buckets
    own, other = split_buckets({"H": {"h|0": domain(90.0)}, "KL": {},
                                "D": {"d|0": domain(80.0)}}, "IG")
    check("own", own, {"H": {"h|0": domain(90.0)}, "KL": {}})
    check("other", other, {"D": {"d|0": domain(80.0)}})


def test_what_tells_alpha_from_delta():
    from receptors import contradicted_class
    alpha, delta = "FGSGTKLNVKP", "FGKGTRVTVEP"
    for name, chain, receptor, evidence, expected in (
            ("TRDJ in an alpha/beta run", "A", "TCRAB", {"j_gene": "TRDJ1"}, "D"),
            ("TRAJ in a gamma/delta run", "D", "TCRGD", {"j_gene": "TRAJ33"}, "A"),
            ("TRAJ agrees", "A", "TCRAB", {"j_gene": "TRAJ33", "fr4": alpha}, None),
            ("a delta FR4 with no J gene", "A", "TCRAB", {"j_gene": "-", "fr4": delta}, "D"),
            ("a delta FR4 placed on a TRAJ gene", "A", "TCRAB",
             {"j_gene": "TRAJ33", "fr4": delta}, "D"),
            ("a near-delta FR4 on a TRAJ gene is alpha", "A", "TCRAB",
             {"j_gene": "TRAJ45", "fr4": "FGKGTQLIIEP"}, None),
            ("a delta C gene", "A", "TCRAB", {"c_gene": "TRDC"}, "D"),
            ("an alpha FR4 in a gamma/delta run", "D", "TCRGD", {"fr4": alpha}, "A"),
            ("nothing to ask", "A", "TCRAB", {"j_gene": None}, None),
            ("a cut FR4", "A", "TCRAB", {"fr4": delta[:6]}, None),
            ("beta is never asked", "B", "TCRAB", {"j_gene": "TRDJ1"}, None)):
        check(name, contradicted_class(chain, receptor, **evidence), expected)


D_HIT = {
    "vAlignment": "68|362|383|0|290||900.0", "jAlignment": "19|71|71|310|362||520.0",
    "dGene": "IGHD2-8", "dHit": "IGHD2-8*00", "dAlignment": "48|56|93|296|304||40.0",
    "vdJunctionLen": "6", "djJunctionLen": "6",
    "allDHits": "IGHD2-8*00(40),TRBD1*00(35),TRBD2*00(30)",
    "allDAlignments": "48|56|93|296|304||40.0;12|19|36|295|302||35.0;30|36|48|303|309||30.0",
    "mixcrSegmentsNt": "0:0:0:12|2:0:13:20|3:0:21:30",
}


def test_a_beta_chain_keeps_the_best_d_gene_of_its_own():
    from receptors import keep_own_d
    kept = keep_own_d(D_HIT, "B")
    check("the best TRBD, not the antibody's",
          (kept["dGene"], kept["dHit"], kept["dAlignment"]),
          ("TRBD1", "TRBD1*00", "12|19|36|295|302||35.0"))
    check("the junctions follow it", (kept["vdJunctionLen"], kept["djJunctionLen"]), ("5", "8"))
    check("the other D's segments are dropped", kept["mixcrSegmentsNt"], "")
    check("the given hit is not changed", D_HIT["dGene"], "IGHD2-8")


def test_a_chain_without_a_d_gene_of_its_own_has_none():
    from receptors import keep_own_d
    for name, chain, hit in (
            ("alpha has no D", "A", D_HIT),
            ("beta with an antibody's D only", "B",
             dict(D_HIT, allDHits="IGHD2-8*00(40)", allDAlignments="48|56|93|296|304||40.0"))):
        kept = keep_own_d(hit, chain)
        check(name, (kept["dGene"], kept["dHit"], kept["dAlignment"], kept["vdJunctionLen"]),
              ("", "", "", "no_d_gene"))
        check("%s: the V and J segments stay" % name, kept["mixcrSegmentsNt"], "0:0:0:12|3:0:21:30")


def test_a_right_d_gene_and_an_antibody_s_are_left_alone():
    from receptors import keep_own_d
    right = dict(D_HIT, dHit="TRBD2*00", dGene="TRBD2")
    check("beta with TRBD", keep_own_d(right, "B"), right)
    check("antibody", keep_own_d(D_HIT, "H"), D_HIT)
    check("no D at all", keep_own_d(dict(D_HIT, dHit="-"), "A"), dict(D_HIT, dHit="-"))


def test_a_t_cell_constant_gene_goes_to_its_side():
    from annotate import constant_side
    check("sides", [constant_side({"cGene": g}) for g in
                    ("TRBC1", "TRDC", "TRAC", "TRGC2", "IGHG1", "IGKC", "IGLC2", "", "-")],
          ["heavy", "heavy", "light", "light", "heavy", "light", "light", None, None])


def tcr_run(receptor, chains, reads, residues=None):
    """An annotate run over amino-acid reads: chains is [(id, well, declared)] or whole
    report records, reads is {bucket: [record id or (record id, domain start)]}, and
    residues gives a record's own residues, {record id: {position: residue}}."""
    work = tempfile.mkdtemp()
    report = os.path.join(work, "report.json")
    json.dump({"sequences": [
        c if isinstance(c, dict) else
        {"id": c[0], "plate": "P1", "well": c[1], "chain": c[2], "source": "merged"}
        for c in chains]}, open(report, "w"))
    extra = ["--amino-acid", "--chains-declared", "--receptor", receptor]
    for bucket, records in reads.items():
        path = os.path.join(work, bucket + ".csv")
        placed = [r if isinstance(r, tuple) else (r, 0) for r in records]
        write_anarci_typed(path, [(r + "|0", "150.0", start) for r, start in placed], bucket,
                           {r + "|0": given for r, given in (residues or {}).items()})
        extra += ["--csv_%s" % bucket.lower(), path]
    pairs, sequences = os.path.join(work, "pairs.tsv"), os.path.join(work, "sequences.tsv")
    result = run_annotate(work, report,
                          extra + ["--out_pairs_tsv", pairs, "--out_sequences_tsv", sequences])
    return (result, list(csv.DictReader(open(pairs), delimiter="\t")),
            {r["well"] + r["chain"]: r for r in csv.DictReader(open(sequences), delimiter="\t")})


def test_an_alpha_beta_well_pairs_when_anarci_calls_the_alpha_delta():
    result, pairs, sequences = tcr_run(
        "TCRAB", [("a", "A1", "TRA"), ("b", "A1", "TRB")], {"D": ["a"], "B": ["b"]})
    check("paired", [a["pairStatus"] for a in result["annotations"]], ["Paired", "Paired"])
    check("the class shown is alpha", sequences["A1TRA"]["observedChain"], "A")
    check("the label agrees", sequences["A1TRA"]["qcReason"], "Passed")
    check("one pair with both sides", [(p["heavy_aa_CDR3"] != "", p["light_aa_CDR3"] != "")
                                       for p in pairs], [(True, True)])


def test_a_chain_of_another_receptor_fails_with_its_own_reason():
    result, _pairs, sequences = tcr_run(
        "IG", [("h", "A1", "IGH"), ("k", "A1", "IGK"), ("b", "B1", "TRB")],
        {"H": ["h"], "KL": ["k"], "B": ["b"]})
    check("the antibody passes", sequences["A1IGH"]["qcReason"], "Passed")
    check("the T-cell chain does not", sequences["B1TRB"]["qcReason"], "Other receptor")
    check("it is no chain of the run", sequences["B1TRB"]["observedChain"], "")
    check("the well says why", {w["well"]: w["reason"] for w in result["wells"]},
          {"A1": "Passed", "B1": "Other receptor"})
    help_ = {r["label"]: r["help"] for r in result["reasonHelp"]}
    check("the help names the setting", "This run is set to Antibody" in help_["Other receptor"], True)


DELTA_FR4 = dict(zip(range(118, 129), "FGKGTRVTVEP"))


def test_a_delta_chain_is_no_alpha_chain_without_a_j_gene():
    _result, _pairs, sequences = tcr_run(
        "TCRAB", [("d", "A1", ""), ("a", "B1", "")], {"D": ["d", "a"]}, {"d": DELTA_FR4})
    check("a delta FR4", (sequences["A1"]["qcReason"], sequences["A1"]["observedChain"]),
          ("Other receptor", ""))
    check("another FR4", (sequences["B1"]["qcReason"], sequences["B1"]["observedChain"]),
          ("Passed", "A"))


def test_a_chain_that_may_be_alpha_or_delta_gets_a_warning():
    # Two residues away from a delta FR4, so it tells neither.
    unclear = dict(DELTA_FR4)
    unclear.update({127: "Q", 128: "S"})
    result, _pairs, sequences = tcr_run(
        "TCRAB", [("d", "A1", ""), ("a", "B1", "")], {"D": ["d"], "A": ["a"]},
        {"d": unclear, "a": unclear})
    check("ANARCI said delta", sequences["A1"]["qcReason"], "Alpha or delta unclear")
    check("ANARCI said alpha", sequences["B1"]["qcReason"], "Passed")
    help_ = {r["label"]: r["help"] for r in result["reasonHelp"]}
    check("the help says what ANARCI read", "reads the chain as delta"
          in help_["Alpha or delta unclear"], True)


def test_a_second_domain_of_another_receptor_fails_the_read():
    _result, _pairs, sequences = tcr_run(
        "TCRAB", [("s", "A1", ""), ("o", "B1", ""), ("a", "C1", "")],
        {"A": ["s", "o", "a"], "G": [("s", 140), ("o", 60)]})
    check("a domain after the run's own", sequences["A1"]["qcReason"], "Other receptor")
    check("an overlapping one is the same domain", sequences["B1"]["qcReason"], "Passed")
    check("one domain", sequences["C1"]["qcReason"], "Passed")


def test_a_broken_merge_does_not_hide_another_receptor():
    report = [{"id": "m", "plate": "P1", "well": "A1", "chain": "", "source": "merged",
               "alternatives": [{"id": "f", "source": "forward"}, {"id": "r", "source": "reverse"}]}]
    _result, _pairs, sequences = tcr_run("IG", report, {"B": ["f"]})
    check("the forward read tells", sequences["A1"]["qcReason"], "Other receptor")
    _result, _pairs, sequences = tcr_run("IG", report, {"B": ["x"]})
    check("nothing numbered", sequences["A1"]["qcReason"], "Annotation failed")


def test_a_two_domain_read_is_checked_for_alpha_and_delta():
    both = {"A": ["x"], "G": [("x", 140)]}
    result, pairs, _sequences = tcr_run("TCRGD", [("x", "A1", "")], both)
    check("an alpha domain is no delta",
          [(a.get("otherReceptor"), a.get("observedChain")) for a in result["annotations"]],
          [("TRA", None)])
    check("the well says why", result["wells"][0]["reason"], "Other receptor")
    check("no pair", len(pairs), 0)
    result, pairs, _sequences = tcr_run("TCRGD", [("x", "A1", "")], both, {"x": DELTA_FR4})
    check("a delta domain pairs with its gamma",
          [a["pairStatus"] for a in result["annotations"]], ["Paired", "Paired"])
    unclear = dict(DELTA_FR4)
    unclear.update({127: "Q", 128: "S"})
    result, _pairs, _sequences = tcr_run("TCRGD", [("x", "A1", "")], both, {"x": unclear})
    check("only the delta side is unclear",
          {a["observedChain"]: a.get("classUnclear") for a in result["annotations"]},
          {"D": True, "G": None})


def many_reads_run(receptor, residues, j_gene="TRAJ33", anarci="A"):
    """One nanopore well with one alpha-side consensus, whose J MiXCR placed on `j_gene`."""
    work = tempfile.mkdtemp()
    at = lambda name: os.path.join(work, name)
    json.dump({"sequences": [
        {"id": "m0", "plate": "P1", "well": "A1", "chain": "", "source": "consensus",
         "side": "light", "sideTag": "KL", "sideReads": {"light": 20}, "pairKey": "P1|A1",
         "candidates": [{"id": "m0_c1", "readSupport": 18, "side": "light", "locus": "TRA",
                         "length": 390, "meanQuality": 30}]}]}, open(at("report.json"), "w"))
    write_anarci_typed(at("a.csv"), [("m0_c1|0", "150.0", 0)], anarci, {"m0_c1|0": residues})
    with open(at("mixcr.tsv"), "w") as handle:
        header = full_header("descrsR1\ttopChains\tbestVGene\tbestJGene\tbestVHit\tbestJHit\n")
        # The columns a nanopore set and a T-cell run need on top.
        handle.write(header.rstrip("\n") + "\tpositionOfCDR3Begin\tpositionOfFR4Begin"
                     "\tallDHitsWithScore\tallDAlignments\n")
        handle.write("m0_c1\tTRA\tTRAV29DV5\t%s\tTRAV29DV5*00\t%s*00\n" % (j_gene, j_gene))
    return run_annotate(work, at("report.json"), [
        "--amino-acid", "--multi-consensus", "--receptor", receptor, "--mixcr", at("mixcr.tsv"),
        "--csv_%s" % anarci.lower(), at("a.csv"), "--out_consensuses", at("c.json")])


def test_a_nanopore_delta_consensus_on_a_traj_gene_is_no_alpha():
    result = many_reads_run("TCRAB", DELTA_FR4)
    called = result["annotations"][0]
    check("the side fails", (called.get("otherReceptor"), called.get("observedChain")),
          ("TRD", None))
    check("the well says why", [w["reason"] for w in result["wells"]], ["Other receptor"])
    check("it is listed as not productive",
          [r["productive"] for r in called["consensusList"]], ["no"])
    result = many_reads_run("TCRAB", {})
    check("an alpha consensus is called", result["annotations"][0]["observedChain"], "A")
    check("without the reason", "Other receptor" in result["annotations"][0]["callReasons"], False)


def test_an_unclear_nanopore_chain_gets_the_warning():
    unclear = dict(DELTA_FR4)
    unclear.update({127: "Q", 128: "S"})
    result = many_reads_run("TCRAB", unclear, "-", anarci="D")
    check("flagged", result["annotations"][0].get("classUnclear"), True)
    check("the help explains it", "Alpha or delta unclear"
          in [h["label"] for h in result["reasonHelp"]], True)


def test_greek_letters_name_isotypes_in_an_antibody_run():
    _result, pairs, sequences = tcr_run(
        "IG", [("h", "A1", "gamma"), ("k", "A1", "kappa")], {"H": ["h"], "KL": ["k"]})
    check("the heavy chain agrees with its name", sequences["A1gamma"]["qcReason"], "Passed")
    check("the two pair", len(pairs), 1)
    _result, _pairs, sequences = tcr_run(
        "TCRGD", [("d", "A1", "gamma"), ("g", "B1", "gamma")], {"D": ["d"], "G": ["g"]},
        {"d": DELTA_FR4})
    check("in a T-cell run they name chains",
          (sequences["A1gamma"]["qcReason"], sequences["B1gamma"]["qcReason"]),
          ("Chain label disagrees", "Passed"))


def test_a_many_reads_well_of_another_receptor_says_so():
    from annotate import sequence_reason
    check("the reason goes on", sequence_reason(
        {"callReasons": ["Other receptor"]}, {"source": "none"}), "Other receptor")


def test_the_help_uses_the_receptor_s_words():
    from annotate import reason_help
    help_ = {r["label"]: r["help"] for r in reason_help(True, receptor="TCRGD")}
    check("pair", help_["Missing chain"], "Only one chain of a paired T-cell receptor was found.")
    check("sides", any("delta or gamma chain's reads" in h for h in help_.values()), True)


for name, fn in sorted(globals().items()):
    if name.startswith("test_"):
        fn()

if FAILURES:
    print("FAIL (%d)" % len(FAILURES))
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("ok")
