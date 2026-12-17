"""Checks for the AIRR Rearrangement export.

Standard library only. Run it by hand from this directory:

    python3 test_airr.py

The fixtures are invented: one residue letter per IMGT position and one fixed codon per
letter, so every expected sequence and coordinate is computable from the position numbers.
"""

import csv
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
sys.path.insert(0, SRC)

import airr  # noqa: E402
from annotate import MIXCR_FIELDS, reverse_complement  # noqa: E402
from regions import CONSERVED, junction  # noqa: E402

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append("%s\n     got  %r\n     want %r" % (name, got, want))


LETTERS = "ACDEFGHIKLMNPQRSTVWY"
# One codon per letter, none of them a stop.
CODON = {"A": "GCT", "C": "TGT", "D": "GAT", "E": "GAA", "F": "TTT", "G": "GGT", "H": "CAT",
         "I": "ATT", "K": "AAA", "L": "CTT", "M": "ATG", "N": "AAT", "P": "CCT", "Q": "CAA",
         "R": "CGT", "S": "TCT", "T": "ACT", "V": "GTT", "W": "TGG", "Y": "TAT"}


def residue(position):
    return LETTERS[position % 20]


POSITIONS = list(range(1, 129))
PROTEIN = "".join(residue(n) for n in POSITIONS)
DOMAIN = "".join(CODON[a] for a in PROTEIN)
FLANK5, FLANK3 = "CCC", "GGGTTT"
READ = FLANK5 + DOMAIN + FLANK3


def nt_of(first, last):
    """The domain bases of IMGT positions first..last."""
    return DOMAIN[3 * (first - 1): 3 * last]


# --- gene alignments -------------------------------------------------------------

def test_a_v_alignment_becomes_a_cigar_on_the_query():
    # The read MiXCR aligned starts 3 bases into a 100-base query. V covers read 0..50 and
    # germline 10..60 of a 300-base gene, with one substitution.
    placed = airr.gene_alignment((10, 60, 0, 50, [("S", 20, "A", "G")]), 300, 3, 100)
    check("leading S and N, then the match, then the trailing S and N",
          placed["cigar"], "3S10N50M47S240N")
    check("query span is 1-based and inclusive", (placed["sequence_start"],
          placed["sequence_end"]), (4, 53))
    check("germline span", (placed["germline_start"], placed["germline_end"]), (11, 60))
    check("a substitution lowers identity", placed["identity"], round(49 / 50, 4))


def test_an_insertion_and_a_deletion_show_as_i_and_d():
    # Germline 0..10 against read 0..10: one base inserted before germline 4, and germline
    # 7 missing from the read.
    placed = airr.gene_alignment((0, 10, 0, 10, [("I", 4, "", "A"), ("D", 7, "C", "")]),
                                 10, 0, 10)
    check("cigar", placed["cigar"], "4M1I3M1D2M")
    check("identity counts the gaps as columns", placed["identity"], round(9 / 11, 4))


def test_an_alignment_whose_mutations_do_not_add_up_is_dropped():
    # The read range is one base longer than the germline walk explains.
    check("no cigar", airr.gene_alignment((0, 10, 0, 11, []), 10, 0, 20), None)


def test_a_deletion_is_a_gap_in_the_sequence_alignment():
    # Germline AAATCCCGGGTTT; the read lacks the T at germline 3.
    read = "AAACCCGGGTTT"
    pair = airr.aligned_pair(read, 0, len(read), 0, [(0, 13, 0, 12, [("D", 3, "T", "")])])
    check("the deleted base shows in both strings", pair, ("AAA-CCCGGGTTT", "AAATCCCGGGTTT"))


def gapped_row(read, alignment):
    return airr.row({"id": "x", "nucleotide": read, "strand": read, "read": read,
                     "nt": {"VDJRegion": read}, "aa": {"VDJRegion": "KPGF"},
                     "germlineAa": "KPGF", "alignments": {"V": (alignment, None)}})


def test_a_deletion_leaves_no_amino_acid_alignment():
    out = gapped_row("AAACCCGGGTTT", (0, 13, 0, 12, [("D", 3, "T", "")]))
    check("neither translation matches a gapped string",
          (out["sequence_alignment_aa"], out["germline_alignment_aa"]), ("", ""))


def test_an_insertion_keeps_the_sequence_translation_only():
    out = gapped_row("AAACCCAGGGTTT", (0, 12, 0, 13, [("I", 6, "", "A")]))
    check("the ungapped sequence keeps its translation",
          (out["sequence_alignment_aa"], out["germline_alignment_aa"]), ("KPGF", ""))


def test_an_insertion_is_a_gap_in_the_germline_alignment():
    # Germline AAACCCGGGTTT; the read carries an extra A before germline 6.
    read = "AAACCCAGGGTTT"
    pair = airr.aligned_pair(read, 0, len(read), 0, [(0, 12, 0, 13, [("I", 6, "", "A")])])
    check("the inserted base has no germline", pair, (read, "AAACCC-GGGTTT"))


def test_bases_no_gene_covers_are_n_in_the_germline():
    read = "AAACCCGGGTTT"
    pair = airr.aligned_pair(read, 0, len(read), 0,
                             [(0, 3, 0, 3, []), (2, 5, 9, 12, [("S", 3, "A", "T")])])
    check("v, n bases, j with a substitution", pair, (read, "AAANNNNNNTAT"))


def test_an_unknown_germline_size_leaves_no_trailing_n():
    placed = airr.gene_alignment((5, 10, 0, 5, []), None, 0, 5)
    check("cigar", placed["cigar"], "5N5M")


# --- junction --------------------------------------------------------------------

def test_the_junction_runs_from_the_conserved_cys_to_the_trp():
    labels = [str(n) for n in POSITIONS]
    residues = [residue(n) for n in POSITIONS]
    amino, bases = junction(labels, residues, CONSERVED["imgt"]["H"],
                            lambda i: DOMAIN[3 * i: 3 * i + 3])
    check("imgt junction is 104..118", amino, "".join(residue(n) for n in range(104, 119)))
    check("its bases are the same codons", bases, nt_of(104, 118))


def test_the_junction_follows_the_scheme_not_the_cdr3():
    labels = [str(n) for n in POSITIONS]
    residues = [residue(n) for n in POSITIONS]
    amino, _ = junction(labels, residues, CONSERVED["kabat"]["H"])
    check("kabat heavy junction is 92..103", amino, "".join(residue(n) for n in range(92, 104)))


def test_a_read_that_stops_before_the_trp_has_no_junction():
    labels = [str(n) for n in range(1, 115)]
    residues = [residue(n) for n in range(1, 115)]
    check("both conserved positions are needed",
          junction(labels, residues, CONSERVED["imgt"]["H"]), ("", ""))


def test_an_insertion_code_inside_the_cdr3_is_kept():
    labels = ["104", "105", "111", "111A", "112", "118"]
    residues = ["C", "A", "R", "G", "D", "W"]
    amino, _ = junction(labels, residues, (104, 118))
    check("111A sits between 111 and 112", amino, "CARGDW")


def test_a_light_chain_exports_no_d_gene():
    record = {"id": "x", "locus": "IGK", "dHit": "IGHD3-10*00", "strand": "ACGTACGTAC",
              "read": "ACGTACGTAC", "alignments": {"D": ((0, 5, 2, 7, []), 20)}}
    out = airr.row(record)
    check("no d call on a light chain", (out["d_call"], out["d_cigar"]), ("", ""))
    out = airr.row(dict(record, locus="IGK/IGL", lightSide=True))
    check("nor on a light chain of unresolved locus", (out["d_call"], out["d_cigar"]),
          ("", ""))
    record["locus"] = "IGH"
    out = airr.row(record)
    check("a heavy chain keeps it", (out["d_call"], out["d_cigar"]),
          ("IGHD3-10*00", "2S5M3S15N"))


# --- columns ---------------------------------------------------------------------

def test_the_required_columns_are_present():
    required = ["sequence_id", "sequence", "rev_comp", "productive", "v_call", "d_call",
                "j_call", "sequence_alignment", "germline_alignment", "junction",
                "junction_aa", "v_cigar", "d_cigar", "j_cigar"]
    check("every required AIRR column", [c for c in required if c not in airr.COLUMNS], [])


def test_a_property_named_like_an_airr_field_is_renamed():
    check("collisions get a suffix, repeats too",
          airr.property_columns(["ELISA", "locus", "ELISA", "a\tb"]),
          ["ELISA", "locus_property", "ELISA_property", "a b"])
    check("so do AIRR fields the export does not write",
          airr.property_columns(["duplicate_count", "clone_id"]),
          ["duplicate_count_property", "clone_id_property"])


# --- the whole script ------------------------------------------------------------

def write_anarci(path, rows, chain_type="H"):
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [
        str(n) for n in POSITIONS]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for record, start in rows:
            writer.writerow([record, "0", chain_type, "120.0", str(start)]
                            + [residue(n) for n in POSITIONS])


def run_annotate(work, sequences, anarci_rows, mixcr_rows, extra=(), scheme="imgt",
                 light_rows=()):
    report = os.path.join(work, "report.json")
    json.dump({"sequences": sequences}, open(report, "w"))
    csv_h = os.path.join(work, "h.csv")
    write_anarci(csv_h, anarci_rows)
    if light_rows:
        csv_kl = os.path.join(work, "kl.csv")
        write_anarci(csv_kl, light_rows, "K")
        extra = ["--csv_kl", csv_kl] + list(extra)
    fasta = os.path.join(work, "sequences.fasta")
    with open(fasta, "w") as handle:
        for s in sequences:
            if s.get("nt"):
                handle.write(">%s\n%s\n" % (s["id"], s["nt"]))
    mixcr = os.path.join(work, "alignments.tsv")
    with open(mixcr, "w") as handle:
        header = ["descrsR1", "topChains", "bestVHit", "bestDHit", "bestJHit",
                  "bestVAlignment", "bestDAlignment", "bestJAlignment", "targetSequences"]
        # annotate.py stops on a missing MiXCR column, so the rest are there and empty.
        header += [c for c in MIXCR_FIELDS.values() if c not in header]
        handle.write("\t".join(header) + "\n")
        for r in mixcr_rows:
            handle.write("\t".join(r + [""] * (len(header) - len(r))) + "\n")
    out_airr = os.path.join(work, "airr.tsv")
    subprocess.run(
        [sys.executable, os.path.join(SRC, "annotate.py"),
         "--report", report, "--scheme", scheme, "--out", os.path.join(work, "a.json"),
         "--csv_h", csv_h, "--sequences", fasta, "--mixcr", mixcr,
         "--out_airr_tsv", out_airr] + list(extra),
        check=True, capture_output=True,
    )
    with open(out_airr) as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


# V: read 0..300 on germline 10..310 of a 320-base gene, one substitution.
# J: read 340..381 on germline 8..49 of a 49-base gene, one base inserted before germline 30.
V_ALIGNMENT = "10|310|320|0|300|SA20G|500.0"
J_ALIGNMENT = "8|49|49|340|382|I30A|60.0"


def mixcr_row(record):
    return [record, "IGH", "IGHV3-23*00", "-", "IGHJ4*00",
            V_ALIGNMENT, "", J_ALIGNMENT, READ]


def sequence(sid, well, nt, source="merged"):
    return {"id": sid, "plate": "P1", "well": well, "chain": "IGH", "source": source,
            "meanQuality": 38, "nt": nt, "pairKey": "P1\u0000" + well}


def write_properties(work, name, by_well):
    path = os.path.join(work, "properties.json")
    values = {"P1\u0000" + well: v for well, v in by_well.items()}
    json.dump([{"name": name, "type": "Double", "values": values}], open(path, "w"))
    return path


def test_a_many_reads_set_exports_its_call_and_its_side_panel_file():
    """A nanopore side takes its bases from the called consensus, not from a record of
    its own name, in the AIRR file and in the reference call alike."""
    work = tempfile.mkdtemp()
    side = {"id": "m0", "plate": "P1", "well": "A1", "chain": "", "source": "consensus",
            "side": "heavy", "sideTag": "H", "sideReads": {"heavy": 20}, "pairKey": "P1\u0000A1",
            "candidates": [{"id": "m0_c1", "readSupport": 18, "side": "heavy", "locus": "IGH",
                            "length": len(READ), "meanQuality": 30}]}
    empty = {"id": "m1", "plate": "P1", "well": "A2", "chain": "", "source": "none",
             "pairKey": "P1\u0000A2", "candidates": []}
    with open(os.path.join(work, "ids.txt"), "w") as handle:
        handle.write("m0_c1\n")
    tables = {
        "assign.tsv": [["readIndex", "status", "parentId", "variantKey", "strand", "aaVariantKey"],
                       ["0", "InVariant", "L1|VH", "k1", "forward", "aa1"]],
        "nt.tsv": [["variantKey", "parentId", "mutations", "mutationCount", "ntSequence",
                    "frameShift"], ["k1", "L1|VH", "SA10C", "1", DOMAIN, "false"]],
        "aa.tsv": [["aaVariantKey", "parentId", "mutations", "mutationCount", "aaSequence"],
                   ["aa1", "L1|VH", "SV4L", "1", "EVQL"]],
        "state.tsv": [["variantKey", "parentId", "position", "state"],
                      ["aa1", "L1|VH", "1", "E"]],
    }
    for name, lines in tables.items():
        with open(os.path.join(work, name), "w") as handle:
            handle.write("".join("\t".join(line) + "\n" for line in lines))
    json.dump([{"name": "L1", "vh": DOMAIN}], open(os.path.join(work, "leads.json"), "w"))
    # The consensus record is in the FASTA under its own name.
    fasta = os.path.join(work, "nucleotide.fasta")
    with open(fasta, "w") as handle:
        handle.write(">m0_c1\n%s\n" % READ)
    at = lambda name: os.path.join(work, name)
    rows = run_annotate(
        work, [side, empty], [("m0_c1|0", 1)], [mixcr_row("m0_c1")],
        ["--sequences", fasta, "--multi-consensus", "--pair-by-side",
         "--out_consensuses", at("consensuses.json"), "--out_clones_tsv", at("clones.tsv"),
         "--parent_leads", at("leads.json"), "--parent_assignments", at("assign.tsv"),
         "--parent_read_ids", at("ids.txt"), "--parent_variants", at("nt.tsv"),
         "--parent_aa_variants", at("aa.tsv"), "--parent_state_matrix", at("state.tsv"),
         "--out_parent_state_tsv", at("parent_state.tsv")],
    )
    check("one clone", len(rows), 1)
    check("the called consensus's bases", rows[0]["sequence"], READ)
    check("its junction", rows[0]["junction"], nt_of(104, 118))
    check("its V alignment", rows[0]["v_call"], "IGHV3-23*00")
    clone = next(csv.DictReader(open(at("clones.tsv")), delimiter="\t"))
    check("its reference", clone["heavy_parent_lead"], "L1")
    check("its mutations", clone["heavy_parent_aaMutations"], "SV4L")
    listed = json.load(open(at("consensuses.json")))
    check("every sequence is listed", [e["id"] for e in listed], ["m0", "m1"])
    check("the call is Main", [r["type"] for r in listed[0]["consensusList"]], ["Main"])
    check("an empty well keeps its reason", listed[1]["callReasons"], ["No consensus"])
    check("no bases in the panel file", "nt" in listed[0], False)


def test_properties_of_two_files_follow_each_other():
    work, other = tempfile.mkdtemp(), tempfile.mkdtemp()
    row = run_annotate(
        work, [sequence("m0", "A1", READ)], [("m0|0", 1)], [mixcr_row("m0")],
        ["--properties", write_properties(work, "ELISA", {"A1": "1.5"}),
         write_properties(other, "KD", {"A1": "7"})],
    )[0]
    check("both files", [(c, float(row[c])) for c in row if c in ("ELISA", "KD")],
          [("ELISA", 1.5), ("KD", 7.0)])


def test_the_export_writes_the_clones_table_rows():
    work = tempfile.mkdtemp()
    rows = run_annotate(
        work,
        [sequence("m0", "A1", READ),
         # The same chain read off the other strand: the same clone, so no row of its own.
         sequence("m1", "A2", reverse_complement(READ)),
         # A dead read fails QC and stays out of the file.
         sequence("m2", "A3", "", source="none")],
        [("m0|0", 1), ("m1|3", 1)],
        [mixcr_row("m0"), mixcr_row("m1")],
        ["--properties", write_properties(work, "ELISA", {"A1": "1.5", "A2": "0.5"})],
    )
    check("one row per clone and chain", len(rows), 1)
    a1 = rows[0]
    label = a1["cell_id"]
    check("the cell is the clone label", label[:2], "C-")
    check("named by the label and the locus", a1["sequence_id"], label + "|IGH")
    check("no clone columns", [c for c in ("clone_id", "clone_label", "plate", "well")
                               if c in a1], [])
    check("the wells behind the clone", (a1["wells"], a1["well_count"]), ("P1 A1, P1 A2", "2"))
    check("the chains of the first well", a1["sequence"], READ)
    check("mean quality", a1["mean_quality"], "38")
    check("the property is the clones table's value", a1["ELISA"], "1.0")
    check("forward strand", a1["rev_comp"], "F")
    check("productive", a1["productive"], "T")
    check("locus", a1["locus"], "IGH")
    check("calls keep the allele", (a1["v_call"], a1["d_call"], a1["j_call"]),
          ("IGHV3-23*00", "", "IGHJ4*00"))
    check("the alignment is the domain", a1["sequence_alignment"], DOMAIN)
    check("the junction", a1["junction"], nt_of(104, 118))
    check("the junction translates", a1["junction_aa"],
          "".join(residue(n) for n in range(104, 119)))
    check("junction length", a1["junction_length"], str(45))
    check("cdr3 is IMGT 105..117", a1["cdr3"], nt_of(105, 117))
    check("fwr1 starts after the 5' flank", (a1["fwr1_start"], a1["fwr1_end"]),
          ("4", str(3 + 26 * 3)))
    check("fwr4 ends where the domain does", a1["fwr4_end"], str(3 + len(DOMAIN)))
    check("v cigar", a1["v_cigar"], "10N300M%dS10N" % (len(READ) - 300))
    check("v span", (a1["v_sequence_start"], a1["v_sequence_end"],
                     a1["v_germline_start"], a1["v_germline_end"]), ("1", "300", "11", "310"))
    check("v identity", a1["v_identity"], str(round(299 / 300, 4)))
    check("j cigar", a1["j_cigar"], "340S8N22M1I19M%dS" % (len(READ) - 382))
    check("no d alignment, no d cigar", a1["d_cigar"], "")
    inserted = 340 + 22 - len(FLANK5)
    check("both alignments have the domain's length",
          (len(a1["sequence_alignment"]), len(a1["germline_alignment"])),
          (len(DOMAIN), len(DOMAIN)))
    check("the j insertion is a gap in the germline", a1["germline_alignment"][inserted], "-")
    check("the junction's added bases are n", a1["germline_alignment"][330], "N")
    check("a germline with a gap has no amino-acid alignment",
          (a1["sequence_alignment_aa"] != "", a1["germline_alignment_aa"]), (True, ""))
    entries = json.load(open(os.path.join(work, "a.json")))["annotations"]
    check("the junction stays out of annotation.json",
          [k for e in entries for k in ("junctionAa", "junctionNt") if k in e], [])

    reverse = run_annotate(
        tempfile.mkdtemp(),
        [sequence("m1", "A2", reverse_complement(READ))],
        [("m1|3", 1)],
        [mixcr_row("m1")],
    )[0]
    check("the reverse read keeps its sequence as read", reverse["sequence"],
          reverse_complement(READ))
    check("and says it was reverse complemented", reverse["rev_comp"], "T")
    check("coordinates count on the numbered strand",
          (reverse["fwr1_start"], reverse["v_cigar"], reverse["j_cigar"]),
          (a1["fwr1_start"], a1["v_cigar"], a1["j_cigar"]))


def test_the_kabat_junction_and_cdr3_follow_the_scheme():
    row = run_annotate(
        tempfile.mkdtemp(),
        [sequence("m0", "A1", READ)],
        [("m0|0", 1)],
        [mixcr_row("m0")],
        scheme="kabat",
    )[0]
    check("kabat heavy junction is 92..103", row["junction"], nt_of(92, 103))
    check("kabat heavy cdr3 is 95..102", row["cdr3"], nt_of(95, 102))
    check("fwr1 still starts after the 5' flank", row["fwr1_start"], "4")


# The light domain of the scFv: the same protein in other codons, so a search for its
# bases cannot land on the heavy domain.
LIGHT_CODON = {a: c[:2] + ("C" if c[2] != "C" else "A") for a, c in CODON.items()}
LIGHT_CODON.update(M="ATG", W="TGG")
LIGHT_DOMAIN = "".join(LIGHT_CODON[a] for a in PROTEIN)
LINKER = "GGT" * 15
SCFV = FLANK5 + DOMAIN + LINKER + LIGHT_DOMAIN + FLANK3
LIGHT_AT = len(FLANK5) + len(DOMAIN) + len(LINKER)


def test_an_scfv_read_exports_a_heavy_and_a_light_row():
    plain_v = "10|310|320|0|300||500.0"
    rows = run_annotate(
        tempfile.mkdtemp(),
        [dict(sequence("s0", "A1", SCFV), chain="scFv")],
        [("s0|0", 1)],
        [["s0::H", "IGH", "IGHV3-23*00", "-", "IGHJ4*00", plain_v, "", "", DOMAIN],
         ["s0::KL", "IGK", "IGKV1-5*00", "IGHD3-10*00", "IGKJ1*00", plain_v,
          "0|5|20|100|105||10.0", "", LIGHT_DOMAIN]],
        light_rows=[("s0|0", LIGHT_AT // 3)],
    )
    check("one row per domain", len(rows), 2)
    by_locus = {r["locus"]: r for r in rows}
    check("a heavy and a kappa row", sorted(by_locus), ["IGH", "IGK"])
    heavy, light = by_locus["IGH"], by_locus["IGK"]
    check("one clone, so one cell", heavy["cell_id"], light["cell_id"])
    check("both carry the whole read", (heavy["sequence"], light["sequence"]), (SCFV, SCFV))
    check("each alignment is its own domain",
          (heavy["sequence_alignment"], light["sequence_alignment"]), (DOMAIN, LIGHT_DOMAIN))
    check("the light regions count from the read start", light["fwr1_start"],
          str(LIGHT_AT + 1))
    check("the light junction is its own",
          light["junction"], LIGHT_DOMAIN[3 * 103: 3 * 118])
    check("the light v sits after the heavy domain and the linker", light["v_cigar"],
          "%dS10N300M%dS10N" % (LIGHT_AT, len(SCFV) - LIGHT_AT - 300))
    check("the heavy v starts at the domain", heavy["v_cigar"],
          "%dS10N300M%dS10N" % (len(FLANK5), len(SCFV) - len(FLANK5) - 300))
    check("the light chain has no d", (light["d_call"], light["d_cigar"]), ("", ""))


def test_an_amino_acid_set_has_no_nucleotide_columns():
    work = tempfile.mkdtemp()
    rows = run_annotate(
        work,
        [sequence("m0", "A1", "")],
        [("m0|0", 0)],
        [],
        ["--amino-acid"],
    )
    check("one row", len(rows), 1)
    r = rows[0]
    check("no sequence", (r["sequence"], r["rev_comp"], r["junction"], r["v_cigar"]),
          ("", "", "", ""))
    check("the protein instead", r["sequence_aa"], PROTEIN)
    check("the junction in amino acids", r["junction_aa"],
          "".join(residue(n) for n in range(104, 119)))
    check("no genes", (r["v_call"], r["j_call"]), ("", ""))


def test_the_calls_of_a_table_are_the_genes_it_names():
    work = tempfile.mkdtemp()
    genes = {"v": ["IGHV3-23*01", "IGHV3-23D*01"], "j": ["IGHJ4"]}
    (r,) = run_annotate(
        work, [dict(sequence("m0", "A1", ""), genes=genes)], [("m0|0", 0)], [], ["--amino-acid"])
    check("with the allele where there is one", (r["v_call"], r["j_call"]),
          ("IGHV3-23*01, IGHV3-23D*01", "IGHJ4"))


def test_no_gene_of_a_table_is_lost_in_the_calls():
    work = tempfile.mkdtemp()
    two = [dict(sequence("m0", "A1", ""), genes={"v": ["IGHV3-23*01", "IGHV3-30"], "j": ["IGHJ4"]}),
           dict(sequence("m1", "B2", ""), genes={"v": ["IGHV3-23"], "j": ["IGHJ4*02", "IGHJ6"]})]
    (r,) = run_annotate(work, two, [("m0|0", 0), ("m1|0", 0)], [], ["--amino-acid"])
    check("names with and without an allele, from both rows", (r["v_call"], r["j_call"]),
          ("IGHV3-23*01, IGHV3-30", "IGHJ4*02, IGHJ6"))


for name, fn in sorted(globals().items()):
    if name.startswith("test_"):
        fn()

if FAILURES:
    print("FAIL (%d)" % len(FAILURES))
    for f in FAILURES:
        print("  -", f)
    sys.exit(1)
print("ok")
