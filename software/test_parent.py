"""Checks for the lead (parent) join: mitool's per-read table back onto clones.

Standard library only. Run it by hand from this directory:

    python3 test_parent.py

The fixtures are invented: short sequences and hand-written mitool tables in the
shape `repertoire analyze --read-assignments` writes.
"""

import csv
import json
import random
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "src"))

import annotate  # noqa: E402
import parent  # noqa: E402


def write_tsv(path, header, rows):
    with open(path, "w", newline="") as handle:
        w = csv.writer(handle, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


ASSIGN_HEADER = ["readIndex", "status", "parentId", "variantKey", "strand", "aaVariantKey"]
VARIANT_HEADER = ["variantKey", "parentId", "mutations", "mutationCount"]
AA_HEADER = ["aaVariantKey", "parentId", "mutations", "mutationCount"]


class PrepareTest(unittest.TestCase):
    def test_writes_reads_in_order_and_one_parent_per_part(self):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "seq.fasta").write_text(">r1\nacgt\n>r2\n\n>r3 extra words\nGG\nTT\n")
            (d / "leads.json").write_text(json.dumps([
                {"name": "L1", "vh": "ac gt\n12", "vl": ""},
                {"name": "", "vh": "AAAA"},
                {"name": "L2", "scfv": "CCCC"},
            ]))
            parent.prepare(d / "seq.fasta", d / "leads.json", d / "r.fastq", d / "ids.txt", d / "p.fa")
            self.assertEqual((d / "p.fa").read_text(), ">L1|VH\nACGT\n>L2|scFv\nCCCC\n")
            self.assertEqual((d / "ids.txt").read_text().split(), ["r1", "r2", "r3"])
            lines = (d / "r.fastq").read_text().splitlines()
            self.assertEqual(lines[0:4], ["@0", "ACGT", "+", "IIII"])
            # An empty record keeps its index with a placeholder base.
            self.assertEqual(lines[4:6], ["@1", "N"])
            self.assertEqual(lines[8:10], ["@2", "GGTT"])

    def test_rejects_a_non_nucleotide_lead(self):
        with self.assertRaises(ValueError):
            parent.parents_from_leads([{"name": "L1", "vh": "EVQLVESGG"}])


class ReadCallsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.dir.name)
        (d / "ids.txt").write_text("a\nb\nc\n")
        write_tsv(d / "assign.tsv", ASSIGN_HEADER, [
            ["0", "InVariant", "L1|VH", "k1", "forward", "aa1"],
            ["1", "IncompleteParentCoverage", "", "", "", ""],
            ["2", "VariantDropped", "L1|VH", "k9", "forward", ""],
        ])
        write_tsv(d / "nt.tsv", VARIANT_HEADER, [["k1", "L1|VH", "SA10C", "1"]])
        write_tsv(d / "aa.tsv", AA_HEADER, [["aa1", "L1|VH", "SY4S", "1"]])
        self.d = d

    def tearDown(self):
        self.dir.cleanup()

    def calls(self):
        d = self.d
        return parent.read_calls(d / "assign.tsv", d / "ids.txt", d / "nt.tsv", d / "aa.tsv")

    def test_maps_each_read_index_to_its_id(self):
        calls = self.calls()
        self.assertEqual(calls["a"]["lead"], "L1")
        self.assertEqual(calls["a"]["ntMutations"], "SA10C")
        self.assertEqual(calls["a"]["aaMutations"], "SY4S")
        self.assertEqual(calls["a"]["aaMutationCount"], 1)
        self.assertEqual(calls["b"], {"status": "IncompleteParentCoverage"})
        self.assertEqual(calls["c"], {"status": "VariantDropped"})

    def test_a_missing_read_fails_loudly(self):
        (self.d / "ids.txt").write_text("a\nb\nc\nd\n")
        with self.assertRaises(ValueError):
            self.calls()


def call(parent_id, key, aa="", status="InVariant"):
    return {"status": status, "parentId": parent_id, "lead": parent.lead_of(parent_id),
            "variantKey": key, "aaVariantKey": aa}


class CloneCallTest(unittest.TestCase):
    def test_all_wells_agree(self):
        c = parent.clone_call([{"parent": call("L1|VH", "k1")}] * 2)
        self.assertEqual((c["variantKey"], c["status"]), ("k1", parent.AGREED))

    def test_majority_wins_and_is_flagged(self):
        c = parent.clone_call([{"parent": call("L1|VH", "k1")}, {"parent": call("L1|VH", "k2")},
                               {"parent": call("L1|VH", "k2")}])
        self.assertEqual((c["variantKey"], c["status"]), ("k2", parent.WELLS_DISAGREE))

    def test_some_wells_not_aligned(self):
        c = parent.clone_call([{"parent": call("L1|VH", "k1")},
                               {"parent": {"status": "IncompleteParentCoverage"}}])
        self.assertEqual((c["variantKey"], c["status"]), ("k1", parent.SOME_NOT_ALIGNED))

    def test_no_aligned_well(self):
        c = parent.clone_call([{"parent": {"status": "NoAlignment"}}])
        self.assertEqual(c, {"status": parent.NOT_ALIGNED})

    def test_chains_on_different_leads_are_flagged(self):
        members = [{"heavy": {"parent": call("A|VH", "k1")}, "light": {"parent": call("B|VL", "k2")}}]
        cells, (heavy, light) = parent.clone_cells(members)
        self.assertEqual(heavy["status"], parent.LEADS_DISAGREE)
        self.assertEqual(light["status"], parent.LEADS_DISAGREE)
        self.assertEqual(len(cells), len(parent.side_columns()))


class StateMatrixTest(unittest.TestCase):
    def test_rows_are_rekeyed_by_clone_and_a_shared_variant_is_written_per_clone(self):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            write_tsv(d / "sm.tsv", ["variantKey", "parentId", "position", "state"], [
                ["aa1", "L1|VH", "1", "E"], ["aa1", "L1|VH", "2", "V"],
                ["aa2", "L1|VL", "1", "D"], ["aa3", "L1|VH", "1", "Q"],
            ])
            heavy = call("L1|VH", "k1", aa="aa1")
            rows = [("cloneA", heavy, call("L1|VL", "k2", aa="aa2")), ("cloneB", heavy, None)]
            parent.write_state_matrix(d / "out.tsv", rows, d / "sm.tsv")
            out = [l.split("\t") for l in (d / "out.tsv").read_text().splitlines()[1:]]
            self.assertEqual(out, [
                ["cloneA", "L1|VH", "1", "E"], ["cloneB", "L1|VH", "1", "E"],
                ["cloneA", "L1|VH", "2", "V"], ["cloneB", "L1|VH", "2", "V"],
                ["cloneA", "L1|VL", "1", "D"],
            ])



FEATURES = ["VDJRegion", "FR1", "CDR1", "FR2", "CDR2", "FR3", "CDR3", "FR4"]
REGION_ORDER = ["FR1", "CDR1", "FR2", "CDR2", "FR3", "CDR3", "FR4"]


REGION_NT = {"FR1": "GAG", "CDR1": "GTG", "FR2": "CAG", "CDR2": "CTG",
             "FR3": "GAG", "CDR3": "TCT", "FR4": "GGG"}
REGION_AA = {"FR1": "E", "CDR1": "V", "FR2": "Q", "CDR2": "L", "FR3": "E",
             "CDR3": "S", "FR4": "G"}


def filled(parent_id="L1|VH", **over):
    base = dict(call(parent_id, "k1", aa="aa1"),
                ntSequence="".join(REGION_NT[r] for r in annotate_regions()),
                aaSequence="".join(REGION_AA[r] for r in annotate_regions()),
                regionsNt=dict(REGION_NT), regionsAa=dict(REGION_AA))
    entry = {"parent": {**base, **over}}
    return entry, parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated")


def annotate_regions():
    return [f for f in FEATURES if f != "VDJRegion"]


class FillFromReferenceTest(unittest.TestCase):
    def test_a_vh_call_places_an_unnumbered_chain(self):
        entry, done = filled()
        self.assertTrue(done)
        self.assertEqual(entry["observedChain"], "H")
        self.assertEqual(entry["status"], parent.FROM_REFERENCE)
        self.assertEqual(entry["nt"]["VDJRegion"], "GAGGTGCAGCTGGAGTCTGGG")
        self.assertEqual(entry["aa"]["VDJRegion"], "EVQLESG")
        self.assertEqual(entry["nt"]["CDR3"], "TCT")
        self.assertEqual(entry["cdr3LenAa"], 1)
        self.assertEqual((entry["productive"], entry["stopRegion"]), ("yes", ""))

    def test_a_vl_call_is_a_light_chain(self):
        entry, done = filled("L1|VL")
        self.assertTrue(done)
        self.assertEqual(entry["observedChain"], "KL")

    def test_a_frame_shift_or_a_stop_is_not_productive(self):
        entry, _ = filled(frameShift=True)
        self.assertEqual((entry["productive"], entry["stopRegion"]), ("no", "VDJRegion"))
        entry, _ = filled(regionsAa=dict(REGION_AA, CDR3="*"))
        self.assertEqual(entry["productive"], "no")

    def test_an_scfv_call_cannot_stand_in_for_one_chain(self):
        entry, done = filled("L1|scFv")
        self.assertFalse(done)
        self.assertNotIn("observedChain", entry)

    def test_a_domain_cut_short_takes_every_region_from_the_reference(self):
        aa = dict.fromkeys(FEATURES, "")
        aa.update(VDJRegion="EVQLAR", FR1="EVQ", FR3="L", CDR3="AR")
        entry = {"observedChain": "H", "status": "Annotated", "domainComplete": False,
                 "aa": aa, "nt": dict(aa), "cdr3LenAa": 2, "germlineNt": "GAG",
                 "parent": dict(call("L1|VH", "k1"), ntSequence="GAGGTGCAG",
                                aaSequence="EVQ", regionsNt=dict(REGION_NT),
                                regionsAa=dict(REGION_AA))}
        self.assertTrue(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))
        self.assertEqual(entry["aa"]["VDJRegion"], "EVQLESG")
        self.assertEqual((entry["aa"]["FR1"], entry["aa"]["CDR3"]), ("E", "S"))
        self.assertNotIn("germlineNt", entry)
        self.assertEqual(entry["status"], parent.FROM_REFERENCE)

    def test_a_call_missing_a_region_leaves_the_chain_alone(self):
        """Half a domain would key the clone on a fragment, merging antibodies that
        differ only past the regions the call did carry."""
        aa = dict.fromkeys(FEATURES, "")
        aa.update(VDJRegion="EVQLAR", FR1="EVQ")
        entry = {"observedChain": "H", "status": "Annotated", "domainComplete": False,
                 "aa": aa, "nt": dict(aa), "cdr3LenAa": 2,
                 "parent": dict(call("L1|VH", "k1"), ntSequence="GAGGTGCAG",
                                aaSequence="EVQ",
                                regionsNt=dict(REGION_NT, CDR3=""),
                                regionsAa=dict(REGION_AA, CDR3=""))}
        self.assertFalse(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))
        self.assertEqual(entry["status"], "Annotated")
        self.assertEqual(entry["aa"]["FR1"], "EVQ")
        self.assertEqual(entry["cdr3LenAa"], 2)

    def test_a_whole_domain_or_a_call_on_the_other_side_is_left_alone(self):
        entry = {"observedChain": "H", "status": "Annotated", "domainComplete": True,
                 "parent": dict(call("L1|VH", "k1"), ntSequence="GAG")}
        self.assertFalse(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))
        entry = {"observedChain": "H", "status": "Annotated", "domainComplete": False,
                 "parent": dict(call("L1|VL", "k1"), ntSequence="GAG")}
        self.assertFalse(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))
        self.assertEqual(entry["status"], "Annotated")

    def test_a_read_with_no_variant_is_left_alone(self):
        entry = {"parent": {"status": "IncompleteParentCoverage"}}
        self.assertFalse(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))


def write_anarci_light(path, record):
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [str(n) for n in range(1, 131)]
    letters = "ACDEFGHIKLMNPQRSTVWY"
    with open(path, "w", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(header)
        w.writerow([record, "0", "K", "120.0", "0"] + [letters[n % 20] for n in range(1, 131)])


class AnnotateWithReferenceTest(unittest.TestCase):
    """A heavy chain ANARCI cannot number, paired with a light chain it can, in one well."""

    def test_the_unnumbered_chain_becomes_a_passed_clone_through_its_reference(self):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "report.json").write_text(json.dumps({"sequences": [
                {"id": "m0", "plate": "P1", "well": "A1", "chain": "IGH", "source": "merged"},
                {"id": "m1", "plate": "P1", "well": "A1", "chain": "IGK", "source": "merged"},
            ]}))
            (d / "seq.fasta").write_text(">m0\n%s\n>m1\n%s\n" % ("GGC" * 130, "GCT" * 130))
            (d / "h.csv").write_text("Id\n")
            write_anarci_light(d / "kl.csv", "m1|0")
            (d / "ids.txt").write_text("m0\nm1\n")
            (d / "leads.json").write_text(json.dumps([
                {"name": "L1", "vh": "GAGGTGCAGCTGGTGGAGTCTGGGGGAGGC", "vl": "GCT" * 130},
            ]))
            write_tsv(d / "assign.tsv", ASSIGN_HEADER, [
                ["0", "InVariant", "L1|VH", "k1", "forward", "aa1"],
                ["1", "InVariant", "L1|VL", "k2", "forward", "aa2"],
            ])
            nt_regions = ["GAG", "GTG", "CAG", "CTG", "GTG", "GAG", "TCTGGGGGAGGC"]
            aa_regions = ["E", "V", "Q", "L", "V", "E", "SGGG"]
            write_tsv(d / "nt.tsv",
                      VARIANT_HEADER + ["ntSequence", "frameShift"]
                      + ["nSeq" + r for r in REGION_ORDER], [
                ["k1", "L1|VH", "SA10C", "1", "GAGGTGCAGCTGGTGGAGTCTGGGGGAGGC", "false"]
                + nt_regions,
                ["k2", "L1|VL", "", "0", "GACATCCAG", "false"] + [""] * len(REGION_ORDER),
            ])
            write_tsv(d / "aa.tsv",
                      AA_HEADER + ["aaSequence"] + ["aaSeq" + r for r in REGION_ORDER], [
                ["aa1", "L1|VH", "SV4L", "1", "EVQL"] + aa_regions,
                ["aa2", "L1|VL", "", "0", "DIQ"] + [""] * len(REGION_ORDER),
            ])
            write_tsv(d / "sm.tsv", ["variantKey", "parentId", "position", "state"],
                      [["aa1", "L1|VH", "1", "E"]])
            subprocess.run([sys.executable, os.path.join(HERE, "src", "annotate.py"),
                            "--report", str(d / "report.json"), "--scheme", "imgt",
                            "--sequences", str(d / "seq.fasta"),
                            "--csv_h", str(d / "h.csv"), "--csv_kl", str(d / "kl.csv"),
                            "--chains-declared",
                            "--parent_leads", str(d / "leads.json"),
                            "--parent_assignments", str(d / "assign.tsv"),
                            "--parent_read_ids", str(d / "ids.txt"),
                            "--parent_variants", str(d / "nt.tsv"),
                            "--parent_aa_variants", str(d / "aa.tsv"),
                            "--parent_state_matrix", str(d / "sm.tsv"),
                            "--out_parent_state_tsv", str(d / "state.tsv"),
                            "--out_clones_tsv", str(d / "clones.tsv"),
                            "--out", str(d / "annotation.json")],
                           check=True, capture_output=True)
            result = json.loads((d / "annotation.json").read_text())
            heavy = next(a for a in result["annotations"] if a["id"] == "m0")
            self.assertEqual(heavy["status"], parent.FROM_REFERENCE)
            # The reference track is its own field, so AIRR's germline stays untouched.
            self.assertEqual(heavy["referenceNt"], heavy["nt"]["VDJRegion"])
            self.assertNotIn("germlineNt", heavy)
            self.assertEqual(heavy["pairStatus"], "Paired")
            self.assertEqual(result["notNumbered"], [])
            self.assertEqual([w["verdict"] for w in result["wells"]], ["Passed"])
            rows = list(csv.DictReader((d / "clones.tsv").read_text().splitlines(), delimiter="\t"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["heavy_regionStatus"], parent.FROM_REFERENCE)
            self.assertEqual(rows[0]["heavy_aa_VDJRegion"], "EVQLVESGGG")
            # The clone column the viewer reads shows the reference in the germline slot.
            self.assertEqual(rows[0]["heavy_germlineNt"], heavy["nt"]["VDJRegion"])
            self.assertEqual(rows[0]["heavy_parent_lead"], "L1")
            self.assertEqual(rows[0]["heavy_parent_aaMutations"], "SV4L")
            self.assertEqual(rows[0]["light_parent_lead"], "L1")
            state = (d / "state.tsv").read_text().splitlines()[1].split("\t")
            self.assertEqual(state[1:], ["L1|VH", "1", "E"])



def write_anarci_rows(path, rows):
    """ANARCI CSV rows: (id, chain_type, last numbered IMGT position). Every position
    from 1 holds a residue, so the regions are the scheme's own spans."""
    header = ["Id", "domain_no", "chain_type", "score", "seqstart_index"] + [str(n) for n in range(1, 129)]
    with open(path, "w", newline="") as handle:
        w = csv.writer(handle)
        w.writerow(header)
        for rid, chain_type, last in rows:
            w.writerow([rid, "0", chain_type, "100.0", "0"]
                       + ["A" if n <= last else "-" for n in range(1, 129)])


class ReferenceRegionsTest(unittest.TestCase):
    def number(self, last, flank3="", chain_type="H", part="VH"):
        import refregions
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            write_anarci_rows(d / "h.csv", [("r0|0", chain_type, last)] if chain_type == "H" else [])
            write_anarci_rows(d / "kl.csv", [("r0|0", chain_type, last)] if chain_type != "H" else [])
            seq = "GCT" * 128 + flank3
            by_bucket = {"H": refregions.read_anarci(str(d / "h.csv")),
                         "KL": refregions.read_anarci(str(d / "kl.csv"))}
            for b in ("A", "B", "G", "D"):
                by_bucket[b] = {}
            return refregions.number_part("r0", part, seq, by_bucket, "imgt"), seq

    def test_a_whole_domain_gives_rows_that_add_up_to_the_part(self):
        got, seq = self.number(128, flank3="GGGGGG")
        names = [r["name"] for r in got["regions"]]
        self.assertEqual(names, ["Upstream", "FR1", "CDR1", "FR2", "CDR2", "FR3", "CDR3", "FR4",
                                 "Downstream"])
        self.assertEqual(sum(r["length"] for r in got["regions"]), len(seq))
        self.assertEqual(got["regions"][-1]["length"], 6)
        self.assertNotIn("error", got)

    def test_a_domain_cut_in_cdr3_stops_auto_and_guesses_cdr3_and_fr4(self):
        got, seq = self.number(110)
        self.assertIn("only to CDR3", got["error"])
        rows = {r["name"]: r["length"] for r in got["regions"]}
        self.assertEqual(rows["FR4"], 33)
        self.assertEqual(sum(rows.values()), len(seq))

    def test_a_vh_part_that_reads_as_light_is_refused(self):
        got, _ = self.number(128, chain_type="K")
        self.assertEqual(got["error"], "it reads as a light chain")

    def test_the_overlay_drops_empty_rows_and_tiles_sub_regions(self):
        import refregions
        rows = [{"name": "Upstream", "length": 0}, {"name": "FR1", "length": 6},
                {"name": "CDR3", "length": 9, "children": [
                    {"name": "Graft", "length": 6}, {"name": "Rest", "length": 3}]}]
        got = refregions.overlay({"L1|VH": {"regions": rows}})
        regions = got["parents"]["L1|VH"]["regions"]
        self.assertEqual([(r["name"], r["begin"], r["end"]) for r in regions],
                         [("FR1", 0, 6), ("CDR3", 6, 15)])
        self.assertEqual([(c["name"], c["begin"], c["end"]) for c in regions[1]["children"]],
                         [("Graft", 6, 12), ("Rest", 12, 15)])

    def test_an_imputed_region_takes_the_flank_beyond_it(self):
        import refregions
        rows = [{"name": "Upstream", "length": 9}, {"name": "FR1", "length": 6},
                {"name": "CDR3", "length": 9}, {"name": "FR4", "length": 6},
                {"name": "Downstream", "length": 9}]
        got = refregions.overlay({"L1|VH": {"regions": rows}}, ["FR1"])
        marked = [r["name"] for r in got["parents"]["L1|VH"]["regions"] if r.get("imputed")]
        self.assertEqual(marked, ["Upstream", "FR1"])

    def test_an_scfv_part_is_marked_on_both_sides(self):
        import refregions
        rows = [{"name": "H_FR1", "length": 6}, {"name": "H_FR4", "length": 6},
                {"name": "Linker", "length": 9}, {"name": "L_FR1", "length": 6},
                {"name": "L_FR4", "length": 6}]
        got = refregions.overlay({"L1|scFv": {"regions": rows}}, ["FR1", "FR4"])
        marked = [r["name"] for r in got["parents"]["L1|scFv"]["regions"] if r.get("imputed")]
        self.assertEqual(marked, ["H_FR1", "H_FR4", "L_FR1", "L_FR4"])

    def test_an_overlay_with_nothing_imputed_carries_no_flag(self):
        import refregions
        rows = [{"name": "FR1", "length": 6}, {"name": "FR4", "length": 6}]
        got = refregions.overlay({"L1|VH": {"regions": rows}})
        self.assertEqual([r for r in got["parents"]["L1|VH"]["regions"] if "imputed" in r], [])

    def test_sub_regions_take_the_side_of_their_part_or_scfv_row(self):
        import refregions
        borders = {
            "L1|VL": {"regions": [{"name": "CDR1", "length": 6,
                                   "children": [{"name": "Loop", "length": 6}]}]},
            "L2|scFv": {"regions": [{"name": "H_CDR3", "length": 6,
                                     "children": [{"name": "Graft", "length": 6}]}]},
        }
        self.assertEqual(refregions.subregions(borders),
                         [{"side": "light", "name": "Loop"}, {"side": "heavy", "name": "Graft"}])


class RegionColumnsTest(unittest.TestCase):
    def test_a_filled_chain_takes_every_region_from_the_reference_cut(self):
        regions_nt = {"FR1": "GAG", "CDR1": "GGC", "FR2": "TGG", "CDR2": "AGC",
                      "FR3": "TAT", "CDR3": "GCGAGA", "FR4": "TGG", "Graft": "GCG"}
        regions_aa = {"FR1": "E", "CDR1": "G", "FR2": "W", "CDR2": "S",
                      "FR3": "Y", "CDR3": "AR", "FR4": "W", "Graft": "A"}
        entry = {"parent": dict(call("L1|VH", "k1"), ntSequence="NNN", aaSequence="X",
                                regionsNt=regions_nt, regionsAa=regions_aa)}
        self.assertTrue(parent.fill_from_reference(entry, FEATURES, "VDJRegion", "Annotated"))
        self.assertEqual(entry["aa"]["CDR3"], "AR")
        self.assertEqual(entry["aa"]["VDJRegion"], "EGWSYARW")
        self.assertEqual(entry["nt"]["VDJRegion"], "GAGGGCTGGAGCTATGCGAGATGG")
        self.assertEqual(entry["cdr3LenAa"], 2)
        cells, _ = parent.clone_cells([{"heavy": entry, "light": None}],
                                      [{"side": "heavy", "name": "Graft"}])
        self.assertEqual(parent.side_columns([{"side": "heavy", "name": "Graft"}])[7:9],
                         ["heavy_sub_Graft_nt", "heavy_sub_Graft_aa"])
        self.assertEqual(cells[7:9], ["GCG", "A"])



class RescuedChainQc(unittest.TestCase):
    """The double-peak counts behind the "Mixed sequence" warning, for a chain whose
    regions a reference gave it after numbering had already failed."""

    # The read: its bases, and the indexes where the trace shows a second peak.
    READ = {"bases": "AAACCCGGGTTTACGTACGTACGT", "mixed": [3, 4, 5, 12]}
    PEAKS = {"r1": READ}
    SEQUENCE = {"reads": ["r1"]}

    def entry(self, **nt):
        return {"id": "s1", "nt": nt}

    def test_a_rescued_chain_is_counted_over_the_regions_it_now_has(self):
        entry = self.entry(CDR3="CCC", VDJRegion="AAACCCGGGTTT")
        annotate.recount_mixed(entry, self.SEQUENCE, self.PEAKS)
        # CCC sits at 3..5 and every base of it is mixed; the domain adds nothing else.
        self.assertEqual(entry["mixedPositions"], 3)
        self.assertEqual(entry["mixedPositionsDomain"], 3)

    def test_counts_from_the_shorter_regions_are_dropped(self):
        entry = self.entry(CDR3="GGG", VDJRegion="CCCGGG")
        entry["mixedPositions"] = 99
        entry["mixedPositionsDomain"] = 99
        annotate.recount_mixed(entry, self.SEQUENCE, self.PEAKS)
        # GGG is at 6..8, none of them mixed; CCCGGG covers 3..8, so three are.
        self.assertEqual(entry["mixedPositions"], 0)
        self.assertEqual(entry["mixedPositionsDomain"], 3)

    def test_a_chain_with_no_trace_keeps_no_counts(self):
        entry = self.entry(CDR3="CCC", VDJRegion="AAACCCGGGTTT")
        entry["mixedPositions"] = 99
        annotate.recount_mixed(entry, {"reads": []}, {})
        self.assertNotIn("mixedPositions", entry)
        self.assertNotIn("mixedPositionsDomain", entry)

    def test_a_rescued_chain_can_now_raise_the_mixed_warning(self):
        read = {"bases": "A" * 40, "mixed": list(range(20))}
        entry = {"id": "s1", "status": parent.FROM_REFERENCE, "domainComplete": True,
                 "nt": {"CDR3": "A" * 20, "VDJRegion": "A" * 20}}
        annotate.recount_mixed(entry, {"reads": ["r1"]}, {"r1": read})
        _failed, warning = annotate.chain_reasons(entry)
        self.assertIn("Mixed sequence", warning)


class ReferenceTrack(unittest.TestCase):
    """The viewer's mismatch track, filled from the reference instead of the germline."""

    def test_the_track_gives_the_reference_over_the_clones_own_region(self):
        parent_nt = "AAA" + "CAGGTGCAGCTGGTGGAGTCTGGGGGAGGC"
        # The clone is the parent without its first codon and with one base changed.
        clone = list(parent_nt[3:])
        clone[20] = "A" if clone[20] != "A" else "C"
        clone = "".join(clone)
        track = annotate.project_reference(parent_nt, clone)
        self.assertEqual(len(track), len(clone))
        # Position 0 of the clone is position 3 of the parent, so the track starts there.
        self.assertEqual(track, parent_nt[3:3 + len(clone)])
        differ = [i for i, (a, b) in enumerate(zip(track, clone)) if a != b]
        self.assertEqual(differ, [20])

    def test_a_region_the_reference_does_not_reach_stays_a_gap(self):
        parent_nt = "CAGGTGCAGCTGGTGGAGTCTGGGGGAGGC"
        clone = parent_nt + "GGGGGG"
        track = annotate.project_reference(parent_nt, clone)
        self.assertEqual(track, parent_nt + annotate.GERMLINE_GAP * 6)

    def test_an_insertion_does_not_shift_the_reference_past_it(self):
        parent_nt = "CAGGTGCAGCTGGTGGAGTCTGGGGGAGGCTTGGTACAG"
        insert = "AAATTTCCCGGGAAATTTCCCGGG"
        clone = parent_nt[:18] + insert + parent_nt[18:]
        track = annotate.project_reference(parent_nt, clone)
        self.assertEqual(len(track), len(clone))
        # Only the grafted bases lack a reference base above them, and every reference
        # base is placed once, in order. Where the insert meets the parent the two share
        # bases, so which side of the join a base falls on is the aligner's to choose.
        self.assertEqual(track.count(annotate.GERMLINE_GAP), len(insert))
        self.assertEqual(track.replace(annotate.GERMLINE_GAP, ""), parent_nt)
        # The whole point: nothing past the insertion is shifted, so nothing there reads
        # as a mismatch. One offset for the clone would have moved all of it.
        placed = [(a, b) for a, b in zip(track, clone) if a != annotate.GERMLINE_GAP]
        self.assertTrue(all(a == b for a, b in placed))

    def test_a_substitution_still_shows_the_reference_base(self):
        parent_nt = "CAGGTGCAGCTGGTGGAGTCTGGGGGAGGCTTGGTACAG"
        clone = parent_nt[:20] + ("A" if parent_nt[20] != "A" else "C") + parent_nt[21:]
        track = annotate.project_reference(parent_nt, clone)
        self.assertEqual(track, parent_nt)

    def test_scattered_chance_agreement_is_not_enough_for_a_track(self):
        # Two unrelated sequences share many short runs. They add up well past the
        # threshold, but no single run reaches it, so there is nothing to place.
        rng = random.Random(1)
        a = "".join(rng.choice("ACGT") for _ in range(350))
        b = "".join(rng.choice("ACGT") for _ in range(350))
        self.assertEqual(annotate.project_reference(b, a), "")

    def test_a_clone_that_does_not_line_up_gets_no_track(self):
        self.assertEqual(annotate.project_reference("ACGTACGTACGT", "TTTTTTTTTTTT"), "")

    def test_parent_sequences_are_keyed_by_parent_id(self):
        self.assertEqual(
            parent.parent_sequences([{"name": "L1", "vh": "ac gt", "vl": "TTTT"}]),
            {"L1|VH": "ACGT", "L1|VL": "TTTT"})

if __name__ == "__main__":
    unittest.main()
