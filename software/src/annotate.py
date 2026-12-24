"""Join what ANARCI numbered and what MiXCR aligned onto each sequence.

The two run independently. ANARCI finds the reading frame and the chain from the
shape of the sequence, so regions survive with no reference at all; MiXCR adds
the germline, and only when a reference covers the material. A sequence MiXCR
could not place keeps everything ANARCI gave it.

Usage: annotate.py --report report.json --scheme imgt --out annotation.json
                   [--csv_h F] [--csv_kl F] [--csv_a F] [--csv_b F] [--csv_g F]
                   [--csv_d F] [--mixcr F]
"""

import argparse
import base64
import csv
import difflib
import hashlib
import json
import pathlib
import re
import sys

import airr
import parent as parent_calls
from regions import (
    CONSERVED,
    FEATURES,
    BUCKET_TABLE,
    BUCKETS,
    REGION_RANGES,
    REGIONS,
    SCHEMES,
    STATUS_ANNOTATED,
    STATUS_FAILED,
    WHOLE,
    _is_gap,
    build_regions,
    find_sequence,
    junction,
    position_columns,
)

COMPLEMENT = str.maketrans("ACGTNacgtn", "TGCANtgcan")

CODONS = {}
_BASES = "TCAG"
_AMINO = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
for _i, _aa in enumerate(_AMINO):
    CODONS[_BASES[_i // 16] + _BASES[_i // 4 % 4] + _BASES[_i % 4]] = _aa

# More mixed positions than this inside CDR3 make a chain Mixed. Provisional:
# nothing published says when a whole read is mixed.
MIXED_LIMIT = 5

# The same double-peak test over the whole domain, not only the CDR3: a second
# template shows second peaks along the framework too. Higher than MIXED_LIMIT
# because the domain is far longer than the CDR3. Provisional until calibrated
# against a block run on known-mixed wells.
DOMAIN_MIXED_LIMIT = 15

# FR1 and FR4 are conserved frameworks, about 24 and 11 residues. A shorter one
# means the read started inside FR1 or stopped inside FR4, so the VDJRegion is
# clipped even though CDR3 and the genes are sound.
MIN_FR1 = 20
MIN_FR4 = 9

# A read runs from the signal peptide through the V domain and on into the constant region,
# so most reads carry a 3' tail the domain view leaves out. `flank5Nt`/`flank3Nt` report how
# much read sits outside the VDJRegion on each side, so nothing the clone omits is hidden.
# A combined flank larger than a V-plus-constant read explains is unusual and gets a note: it
# can mean a second domain (an scFv read through the linker) or vector past the constant. The
# threshold is a guide, not a rule, and the flag is information, not a fault.
FLANK_UNUSUAL_NT = 230

PASSED = "Passed"
WARNING = "Warning"
FAILED = "Failed"

# The reasons a many-reads (nanopore) side gets no call, from the calling stage.
NO_CONSENSUS = "No consensus"
FRAMESHIFT = "Frameshift in the consensus"
STOP_CODON = "Stop codon"
COMPETING = "Competing consensus"
LOW_SHARE = "Low share of main consensus"
FEW_READS = "Few reads in main consensus"
OTHER_CHAIN = "Other chain in file"
NAMED_ABSENT = "Named chain not found"
NAMED_MINORITY = "Named chain in minority"
# A many-reads file is called for the chain it holds instead of its named one only in a
# swap, so its label mismatch says so; a Sanger read keeps the plain label.
CHAIN_SWAPPED = "Chain label disagrees (swapped)"

# In priority order. A well takes the first reason any of its chains has.
FAILED_REASONS = ["Low read quality", NO_CONSENSUS, NAMED_ABSENT, "Annotation failed",
                  "Incomplete domain",
                  "Non productive", FRAMESHIFT, STOP_CODON, COMPETING, LOW_SHARE, FEW_READS,
                  "Missing chain"]
WARNING_REASONS = ["Mixed sequence", "Chain label disagrees", CHAIN_SWAPPED, "Ambiguous pairing",
                   OTHER_CHAIN, NAMED_MINORITY]

# Which reasons a form can give: the calling stage's only for many-reads sets, which in
# turn have no stop-only "Non productive", no double peaks and no "Low read quality" (a
# sequence without reads gets "No consensus"). Of those, some need file names giving
# the chain.
MANY_READS_ONLY = {NO_CONSENSUS, FRAMESHIFT, STOP_CODON, COMPETING, LOW_SHARE, FEW_READS,
                   OTHER_CHAIN, NAMED_ABSENT, NAMED_MINORITY, CHAIN_SWAPPED}
NOT_MANY_READS = {"Non productive", "Mixed sequence", "Low read quality", "Chain label disagrees"}
CHAIN_NAME_ONLY = {CHAIN_SWAPPED, OTHER_CHAIN, NAMED_ABSENT, NAMED_MINORITY}

# Which well verdicts reach the variants and abundance tables. None lets every well through.
EXPORT_VERDICTS = {"passed": {PASSED}, "passedAndWarning": {PASSED, WARNING}, "all": None}

# What each reason means, for the page. Kept beside the rules so a renamed
# reason or a moved limit cannot leave its explanation behind.
REASON_HELP = {
    "Low read quality": "No read from this well kept enough good bases after trimming, or the file "
                        "could not be read.",
    "Annotation failed": "A read passed the quality threshold, but no variable domain was found "
                         "in the merged sequence or in either read. Often, read errors shift the "
                         "reading frame.",
    "Incomplete domain": "The variable domain stops before CDR3 or FR4, usually because the read "
                         "ended early.",
    "Non productive": "The variable domain has a stop codon.",
    "Missing chain": "Only one chain of a paired antibody was found.",
    "Mixed sequence": "More than %d double peaks in CDR3, or more than %d across the whole "
                      "domain. Usually two templates in one well." % (MIXED_LIMIT, DOMAIN_MIXED_LIMIT),
    "Chain label disagrees": "The file name says one chain, and the sequence reads as another.",
    "Ambiguous pairing": "A well holds more than one candidate for a chain, so the pair cannot be "
                         "chosen.",
    NO_CONSENSUS: "No group of reads with one CDR3 was large enough to build a consensus.",
    FRAMESHIFT: "MiXCR finds the consensus out of frame between FR1 and FR4: an insertion or "
                "deletion shifts the reading frame.",
    STOP_CODON: "The variable domain has a stop codon.",
    NAMED_ABSENT: "The file name says one chain, and the file has no consensus of it. Its "
                  "consensuses of the other chain are listed but not called.",
    CHAIN_SWAPPED: "Each of the well's two files holds the chain the other file is named for, so "
                   "each was called for the chain it holds and the two still pair. The file names "
                   "are probably swapped.",
    NAMED_MINORITY: "The chain the file name says was called, but most of the file's reads are "
                    "the other chain, usually the well's other file leaking in.",
}


class CallSettings:
    """The calling stage's cut-offs for a many-reads set. The call needs at least
    `min_share` of its side's reads, a second productive entry under `max_ratio` of its
    reads, and at least `min_reads` reads (0: no minimum; at or under
    `consensus_min_reads`, the fewest reads any consensus has, it can't fail a call and
    its reason is left out of the help). MiXCR's frame flags count only
    where MiXCR read the block's domain: its CDR3 within `cdr3_shift` nt of the main
    pass's, and its J starting at most `j_gap` nt after its V."""

    def __init__(self, min_share=0.5, max_ratio=0.5, min_reads=3, cdr3_shift=3, j_gap=100,
                 consensus_min_reads=3, other_chain_share=0.1):
        self.min_share, self.max_ratio, self.min_reads = min_share, max_ratio, min_reads
        self.cdr3_shift, self.j_gap = cdr3_shift, j_gap
        self.consensus_min_reads = consensus_min_reads
        # A chain-named file's stray of the other chain warns from this share of the
        # called chain's reads on.
        self.other_chain_share = other_chain_share


def _percent(share):
    return "half" if share == 0.5 else "%g %%" % (100 * share)


def reason_help(many_reads=False, settings=None, chains_declared=False):
    """The reasons the set's form can give, in priority order, with their verdict and
    what each means. A many-reads set without chain names leaves out the reasons that
    need them."""
    settings = settings or CallSettings()
    texts = dict(REASON_HELP)
    texts[OTHER_CHAIN] = ("A file named for one chain holds a consensus of the other chain with at "
                          "least %s of the called chain's reads, and it is not the main consensus of "
                          "the well's other file. Possibly contamination."
                          % _percent(settings.other_chain_share))
    texts[COMPETING] = ("A second productive consensus has at least %s of the main one's reads, "
                        "so the main one can't be chosen. Usually two templates in one well."
                        % _percent(settings.max_ratio))
    texts[LOW_SHARE] = ("The main consensus holds less than %s of its heavy or light chain's reads. The rest are "
                        "in other consensuses, often artefacts, or in groups too small to build "
                        "one." % _percent(settings.min_share))
    texts[FEW_READS] = "The main consensus is built from fewer than %d reads." % settings.min_reads
    leave = (NOT_MANY_READS | ({FEW_READS} if settings.min_reads <= settings.consensus_min_reads
                                else set())
             | (set() if chains_declared else CHAIN_NAME_ONLY)
             if many_reads else MANY_READS_ONLY)
    return ([{"label": r, "verdict": FAILED, "help": texts[r]} for r in FAILED_REASONS
             if r not in leave]
            + [{"label": r, "verdict": WARNING, "help": texts[r]} for r in WARNING_REASONS
               if r not in leave])

NO_PLATE = "No plate"

# What the file name's chain label means, in ANARCI's buckets. Only a label this
# knows is evidence; anything else is a name we cannot read, not a contradiction.
# Every chain word the name pattern reads has a class here. An isotype names
# the constant region of a heavy chain.
DECLARED_CLASS = {
    "igh": "H", "h": "H", "heavy": "H", "vh": "H", "hc": "H", "vhh": "H",
    "igg": "H", "igg1": "H", "igg2": "H", "igg3": "H", "igg4": "H", "igm": "H",
    "iga": "H", "iga1": "H", "iga2": "H", "igd": "H", "ige": "H",
    "igl": "KL", "igk": "KL", "l": "KL", "k": "KL", "light": "KL", "kappa": "KL",
    "lambda": "KL", "vl": "KL", "vk": "KL", "lc": "KL", "kc": "KL",
    "tra": "A", "alpha": "A", "trb": "B", "beta": "B",
    "trg": "G", "gamma": "G", "trd": "D", "delta": "D",
}

# ANARCI numbers kappa and lambda in one light class, but still calls which each is.
CLASS_NAME = {"H": "IGH", "KL": "IGK/IGL", "A": "TRA", "B": "TRB", "G": "TRG", "D": "TRD"}
LOCUS_CLASS = {"IGH": "H", "IGK": "KL", "IGL": "KL", "TRA": "A", "TRB": "B", "TRG": "G",
               "TRD": "D"}
# ANARCI's chain_type to the locus it names, for a light chain.
ANARCI_LOCUS = {"K": "IGK", "L": "IGL"}


def detected_chain(entry):
    """The chain the sequence itself shows: MiXCR's locus where it agrees with
    ANARCI's class, else ANARCI's own call. For a light chain ANARCI tells kappa
    from lambda, so a set with no MiXCR still gets IGK or IGL; it stays IGK/IGL
    only where ANARCI gave no type. Empty where nothing was numbered."""
    observed = entry.get("observedChain", "")
    locus = entry.get("mixcrChains", "")
    if observed and LOCUS_CLASS.get(locus) == observed:
        return locus
    if observed == "KL":
        return ANARCI_LOCUS.get(entry.get("anarciChainType", ""), CLASS_NAME["KL"])
    return CLASS_NAME.get(observed, "")

# The per-side sequence columns a run can carry beyond the eight regions: the
# assembling feature where it spans several of them, and the domain completed from
# germline or reference where imputation ran. Both are written under fixed names, so a
# feature spelled "{FR1Begin:CDR3End}" never reaches a TSV header.
SPAN = "span"
IMPUTED = "imputed"

PAIRED = "Paired"
SINGLE_DOMAIN = "Single domain"
UNPAIRED = "Unpaired"
AMBIGUOUS = "Ambiguous"
NO_SEQUENCE = "No sequence"

# Joins an scFv read's id to a side, so trim writes one record per domain and the
# main align keys each domain's alignment back to the right chain. Part of the
# read id, so MiXCR carries it through descrsR1 the way it does the id itself.
SCFV_ID_SEP = "::"


def chain_class(entry):
    """What the sequence is, preferring what ANARCI saw over what the name said."""
    observed = entry.get("observedChain")
    if observed:
        return observed
    return DECLARED_CLASS.get(entry["declaredChain"].strip().lower(), "")


def pairing_applies(annotations, declared, by_side=False, min_well_share=0.1):
    """Whether the set holds pairs to make.

    A set that names no chain, or names only one across every file, does not.
    Calling those clones unpaired would report a whole heavy-only plate as
    ninety-six failures (R20).

    `by_side`: a many-reads set (nanopore) whose file names give no chain. Its reads
    show which sides each well has, so pairing applies when heavy and light
    sequences each show in at least `min_well_share` of the set's wells. A heavy-only
    plate (VHH) stays single-domain, also when a few wells hold a stray light chain.
    A side counts whether or not it was called, so a paired plate whose light chains
    fail still pairs, and fails "Missing chain" where they do.
    """
    if by_side:
        wells = {(e["plate"], e["well"]) for e in annotations}
        found = {"heavy": set(), "light": set()}
        for e in annotations:
            side = SIDES.get(chain_class(e))
            if side in found:
                found[side].add((e["plate"], e["well"]))
        need = max(1, min_well_share * len(wells))
        return all(len(where) >= need for where in found.values())
    # Counted by class, so a heavy-only plate labelled IgG1 and IgG2 is still
    # one chain. A word with no class counts as its own.
    labels = {e["declaredChain"].strip().lower() for e in annotations}
    labels.discard("")
    return declared and len({DECLARED_CLASS.get(label, label) for label in labels}) >= 2


def mark_stray_sides(annotations, min_well_share=0.1):
    """A many-reads set without chain names where pairing is off because one side
    shows in fewer than `min_well_share` of the wells, while the other reaches it: that
    rare side's sequence is a stray in any well that also holds the main side, and gets
    `straySide`. It then counts in neither the well's verdict nor the exported clone.
    A well holding only the rare side keeps it."""
    wells = {(e["plate"], e["well"]) for e in annotations}
    found = {"heavy": set(), "light": set()}
    for e in annotations:
        side = SIDES.get(chain_class(e))
        if side in found:
            found[side].add((e["plate"], e["well"]))
    need = max(1, min_well_share * len(wells))
    main = [side for side, where in found.items() if len(where) >= need]
    if len(main) != 1:
        return
    for e in annotations:
        side = SIDES.get(chain_class(e))
        if side and side not in main and (e["plate"], e["well"]) in found[main[0]]:
            e["straySide"] = True


def counts_as_chain(entry):
    """Whether a sequence stands for its side of the well in the Plate Map, the
    pairings and the exported clones: not a stray of a rare side, and not a file whose
    named chain wasn't found (it holds only the well's other file's chain)."""
    return (not entry.get("straySide")
            and NAMED_ABSENT not in (entry.get("callReasons") or ()))


def pair_up(annotations, declared, by_side=False, min_well_share=0.1):
    """Hold a clone's two chains together, and say so when they cannot be.

    `declared` is whether the set states a chain at all. Where it does not, the
    material is already one sequence and nothing is held up waiting for a partner
    it was never going to have (R20). An scFv read is the exception: its two
    domains are one molecule, a known pair whatever the set declares.
    """
    # Labels are checked whether or not there are pairs to make: a heavy-only
    # plate that holds a light chain is wrong all the same.
    mismatched = check_labels(annotations)
    construct = [e for e in annotations if e.get("construct")]
    rest = [e for e in annotations if not e.get("construct")]
    unpaired = (_pair_constructs(construct)
                + _pair_declared(rest, declared, by_side, min_well_share))
    return sorted(unpaired), mismatched


def _pair_constructs(annotations):
    """Pair each scFv read's two domains with each other. They are grouped by the
    read id, not the pair key: two scFv reads in one well are two molecules, each
    a complete pair, not four chains competing for one clone."""
    by_read = {}
    for entry in annotations:
        by_read.setdefault(entry["id"], []).append(entry)
    for one, other in by_read.values():
        for a, b in ((one, other), (other, one)):
            a["pairStatus"] = PAIRED
            a["pairedWith"] = sequence_key(b)
    return []


def _pair_declared(annotations, declared, by_side=False, min_well_share=0.1):
    """The declared-chain pairing: a clone's two files held together by their well
    when the set names which chain each file carries, or, `by_side`, a well's heavy
    and light sequences when its reads show both."""
    if not pairing_applies(annotations, declared, by_side, min_well_share):
        for entry in annotations:
            entry["pairStatus"] = SINGLE_DOMAIN
        return []

    groups = {}
    for entry in annotations:
        groups.setdefault(entry.get("pairKey", ""), []).append(entry)

    unpaired = []
    for members in groups.values():
        # Only a read the sequence itself identifies can be a chain of this
        # clone. A protocol fires every primer at every well, so a file that
        # yielded nothing is a failed attempt, not a competing chain, and
        # counting it would make a clean well look ambiguous.
        # A file without its named chain holds only the other file's chain.
        candidates = [m for m in members if m.get("observedChain")
                      and NAMED_ABSENT not in (m.get("callReasons") or ())]
        for member in members:
            if member not in candidates:
                member["pairStatus"] = NO_SEQUENCE

        classes = [chain_class(m) for m in candidates]
        if len(candidates) == 1:
            candidates[0]["pairStatus"] = UNPAIRED
            unpaired.append(where(candidates[0]))
        elif len(candidates) == 2 and classes[0] != classes[1]:
            for one, other in ((candidates[0], candidates[1]), (candidates[1], candidates[0])):
                one["pairStatus"] = PAIRED
                one["pairedWith"] = sequence_key(other)
        elif len(candidates) > 1:
            # Two of the same chain, or more than two. Pairing one of them with
            # a neighbour would be a guess.
            for member in candidates:
                member["pairStatus"] = AMBIGUOUS
                unpaired.append(where(member))

    return unpaired


def check_labels(annotations):
    """Mark every sequence whose file name says one chain and whose bases read
    as another, and list them. Only a clear contradiction counts: an unread
    label on either side is not evidence of anything. An scFv read holds both
    chains, so no single-chain label can contradict it."""
    mismatched = []
    for entry in annotations:
        if entry.get("construct") or NAMED_ABSENT in (entry.get("callReasons") or ()):
            continue
        declared_as = DECLARED_CLASS.get(entry["declaredChain"].strip().lower(), "")
        observed = entry.get("observedChain", "")
        if declared_as and observed and declared_as != observed:
            entry["chainMismatch"] = True
            mismatched.append("%s (name says %s, sequence says %s)"
                              % (where(entry), entry["declaredChain"], observed))
    return sorted(mismatched)


def where(entry):
    return " ".join(x for x in (entry["plate"], entry["well"], entry["declaredChain"]) if x)


# Read by header name. The preset contributes its own columns first and the
# fields the workflow asks for are appended after them, so a column's position
# is not ours to predict.
MIXCR_FIELDS = {
    "id": "descrsR1",
    "chains": "topChains",
    "vGene": "bestVGene",
    "dGene": "bestDGene",
    "jGene": "bestJGene",
    "cGene": "bestCGene",
    "vHit": "bestVHit",
    "dHit": "bestDHit",
    "jHit": "bestJHit",
    "cHit": "bestCHit",
    "isotype": "isotypePrimary",
    "vScore": "bestVHitScore",
    # The V/D/J alignments and the read, for the germline mismatch track. MiXCR's
    # germline feature export cannot render CDR3; the alignments carry the per-gene
    # ranges and mutations needed to rebuild it.
    "vAlignment": "bestVAlignment",
    "dAlignment": "bestDAlignment",
    "jAlignment": "bestJAlignment",
    "readSequence": "targetSequences",
    # Where the main pass puts CDR3 on its input (many-reads sets only), for the frame
    # flags' guard. MiXCR names the CDR3End anchor FR4Begin in the header.
    "cdr3Begin": "positionOfCDR3Begin",
    "cdr3End": "positionOfFR4Begin",
}

# The V/D/J/C coverage markup is read by prefix, not a fixed name: MiXCR renames the
# window feature in the header (e.g. `{CDR1Begin:CDR3End}` becomes `CDR1_TO_CDR3`).
# read_mixcr finds the one `nAnnotationOfSegmentsFor...` column and pairs it with its
# `nSeq...`.
MIXCR_SEGMENTS_PREFIX = "nAnnotationOfSegmentsFor"

# The gene features MiXCR counts mutations over, matching mixcr-clonotyping so the
# columns mean the same thing. A read that does not cover a feature gets MiXCR's
# not-covered token, which the p-column spec turns into NA.
V_CORE = "{FR1Begin:FR3End}"
J_CORE = "FR4"

# MiXCR writes each of these under a header that joins the field and the gene
# feature with no separator, for example "nMutationsCount{FR1Begin:FR3End}" or
# "nMutationsCountFR4". The feature strings here must match the arguments the
# workflow passes to exportAlignments. read_mixcr finds each column by joining
# them; if the header format ever differs it reports the real headers instead of
# guessing (see read_mixcr).
MIXCR_PARAM_FIELDS = {
    "vNtMutCount": ("nMutationsCount", V_CORE),
    "vNtMutRate": ("nMutationsRate", V_CORE),
    "vAaMutCount": ("aaMutationsCount", V_CORE),
    "vAaMutRate": ("aaMutationsRate", V_CORE),
    "jNtMutCount": ("nMutationsCount", J_CORE),
    "jNtMutRate": ("nMutationsRate", J_CORE),
    "jAaMutCount": ("aaMutationsCount", J_CORE),
    "jAaMutRate": ("aaMutationsRate", J_CORE),
    "nMutations": ("nMutationsCount", V_CORE + "," + J_CORE),
    "nAaMutCDR": ("aaMutationsCount", "CDR1,CDR2"),
    "nAaMutFWR": ("aaMutationsCount", "FR1,FR2,FR3,FR4"),
    "vjJunctionLen": ("nLength", "VJJunction"),
    "vdJunctionLen": ("nLength", "VDJunction"),
    "djJunctionLen": ("nLength", "DJJunction"),
}


def _to_number(value):
    """A mutation count or rate as a number, or None for empty / not-covered."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# The germline and mutation fields added for mixcr-clonotyping parity, in one
# place so the sequence table's header and row cannot drift apart. `productive`
# is not here: the sequence table already carries it.
MIXCR_EXTRA_COLUMNS = ["cGene", "cHit", "isotype",
                       "vNtMutCount", "vNtMutRate", "vAaMutCount", "vAaMutRate",
                       "jNtMutCount", "jNtMutRate", "jAaMutCount", "jAaMutRate",
                       "nMutations", "nAaMutCDR", "nAaMutFWR", "fractionCDRMutations"]


# The sequence viewer reads V/D/J/C coverage from a markup string,
# "<id>:<start>+<length>|...", start and length in base 36, positions on the
# sequence it marks. MiXCR writes this for its own VDJRegion; the block re-bases
# it onto its own VDJRegion, in nucleotides.
_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"

# The shared run two VDJRegions of the same molecule must have before their
# offset is trusted. One codon is far too little; a real pair shares most of the
# region, so this only rejects sequences that do not correspond at all.
MIN_SEGMENT_OVERLAP = 30

# The germline-over-read and the block's VDJRegion are the same molecule, but every
# mutation breaks their shared run, so on a heavily mutated V the longest clean run is
# short. This is low enough to still place it, high enough to reject a read that does
# not correspond at all.
MIN_GERMLINE_NT_OVERLAP = 9

# Marks a position the germline does not cover — the non-templated CDR3 junction and
# the flanks. The viewer draws it as "no germline" so a gap is not read as a match.
GERMLINE_GAP = "."


def _to_b36(n):
    if n <= 0:
        return "0"
    out = ""
    while n > 0:
        out = _B36[n % 36] + out
        n //= 36
    return out


def parse_markup(value):
    """The (id, start, length) spans of a markup string. Unreadable parts are skipped."""
    entries = []
    for part in (value or "").split("|"):
        m = re.match(r"^([^:]*):([0-9A-Za-z]+)(?:\+([0-9A-Za-z]+))?$", part)
        if m:
            length = int(m.group(3), 36) if m.group(3) else 1
            entries.append((m.group(1), int(m.group(2), 36), length))
    return entries


def encode_markup(entries):
    return "|".join("%s:%s+%s" % (i, _to_b36(s), _to_b36(n)) for i, s, n in entries)


def project_segments(markup, mixcr_vdj, own_vdj):
    """MiXCR's V/D/J/C spans, moved from the window MiXCR measured them on onto
    the block's own VDJRegion, clipped to it, and stretched to cover the frame.

    The window is CDR1Begin:FR4End, so it is a substring of the block's VDJRegion
    offset by FR1. They are the same molecule, so they share a long run, but
    neither need be a substring of the other: the block's VDJRegion is built
    codon by codon from ANARCI's numbering, so it is a whole number of codons,
    while MiXCR's window is not, and the two are trimmed differently at each end.
    The longest shared run fixes the offset and tolerates staggered ends and the
    odd differing base. `own[i]` is `mixcr[i + offset]`.

    FR1 sits before the window and is part of V; FR4 may run past it and is part
    of J. So the first span is stretched to the start of the block's region and
    the last to its end, which is what shows the whole chain as V(D)J. Returns ""
    when too little is shared to line them up, so a true mismatch shows nothing
    rather than a wrong span.
    """
    if not markup:
        return ""
    offset = _longest_match_offset(mixcr_vdj, own_vdj, MIN_SEGMENT_OVERLAP)
    if offset is None:
        return ""
    n = len(own_vdj)
    out = []
    for seg_id, start, length in parse_markup(markup):
        s = max(0, start - offset)
        e = min(n, start - offset + length)
        if e > s:
            out.append([seg_id, s, e])
    if not out:
        return ""
    out.sort(key=lambda span: span[1])
    out[0][1] = 0
    out[-1][2] = n
    return encode_markup((seg_id, s, e - s) for seg_id, s, e in out)


def project_germline(read, germline, own_vdj, min_overlap=MIN_GERMLINE_NT_OVERLAP):
    """A germline string aligned position-by-position to the block's own VDJRegion,
    for the viewer's mismatch track.

    `germline` is the germline over the read, position-by-position with `read` and
    `GERMLINE_GAP` where no gene is templated. The offset is found from the read, not the
    germline: the read and the block's own VDJRegion are the same sample, so their longest
    shared run is the whole overlap, while the germline breaks from the read at every
    mutation and on a heavily mutated read would share too little to place. `own[i]` is
    `germline[i + offset]`. Positions not covered stay `GERMLINE_GAP`. Returns "" when the
    read does not line up.
    """
    offset = _longest_match_offset(read, own_vdj, min_overlap)
    if offset is None:
        return ""
    out = [GERMLINE_GAP] * len(own_vdj)
    for i in range(len(out)):
        p = i + offset
        if 0 <= p < len(germline):
            out[i] = germline[p]
    return "".join(out)


def recount_mixed(entry, sequence, peaks):
    """Count the double peaks of a chain whose regions a reference just gave it.

    The counts behind the "Mixed sequence" warning are taken while a chain is numbered.
    A chain the reference rescued was never numbered, so it has none, and a chain
    numbered only part way still holds the counts of its shorter regions. Either way
    the well would be judged on regions that are no longer the ones it has, so both are
    dropped and taken again over what the reference gave. A chain with no trace behind
    it, such as one read from FASTA, has nothing to count and keeps none.
    """
    entry.pop("mixedPositions", None)
    entry.pop("mixedPositionsDomain", None)
    reads = [peaks[p] for p in sequence.get("reads", []) if p in peaks]
    if not reads:
        return
    bases = entry.get("nt") or {}
    for field, region in (("mixedPositions", "CDR3"), ("mixedPositionsDomain", WHOLE)):
        mixed = mixed_positions(bases.get(region, ""), reads)
        if mixed is not None:
            entry[field] = mixed


def project_reference(parent_nt, own_vdj, min_overlap=MIN_GERMLINE_NT_OVERLAP):
    """The reference over the clone's own VDJRegion, in the germline track's encoding.

    The viewer draws one mismatch track per chain, so a clone with a reference call
    shows the reference there instead of the germline: for a declared library the
    reference is what the scientist compares against.

    The germline track can take its whole frame from one offset, because the read and
    the block's own region are the same molecule. A clone and its reference are not: a
    graft carries a long insertion, and one offset would line up the side it was taken
    from and draw everything past the insertion as mismatched. So the two are matched
    block by block. A substitution still shows the reference base, which is what the
    viewer marks; a base the clone inserted has no reference base above it and stays
    GERMLINE_GAP. Returns "" when too little matches to place the reference at all.
    """
    if not own_vdj or not parent_nt:
        return ""
    opcodes = difflib.SequenceMatcher(
        None, own_vdj, parent_nt, autojunk=False
    ).get_opcodes()
    # One run this long, not that much agreement spread about. Two unrelated sequences
    # share a great many short runs by chance, which would add up past any threshold and
    # draw a reference over a clone that has none.
    runs = [i2 - i1 for tag, i1, i2, _, _ in opcodes if tag == "equal"]
    if max(runs, default=0) < min_overlap:
        return ""
    out = [GERMLINE_GAP] * len(own_vdj)
    for tag, i1, i2, j1, j2 in opcodes:
        if tag not in ("equal", "replace"):
            continue
        for k in range(min(i2 - i1, j2 - j1)):
            out[i1 + k] = parent_nt[j1 + k]
    return "".join(out)


# Where the letters a fill puts in came from.
GERMLINE_SOURCE = "Germline"
REFERENCE_SOURCE = "Reference"


def overhang(own_vdj, source, min_overlap=MIN_GERMLINE_NT_OVERLAP):
    """What `source` carries before and after the clone's own domain, as
    `(prefix, suffix)`.

    Over the stretch the read covered the two are the same molecule, so the blocks that
    match also say where the clone's domain starts and ends inside the source, and what
    runs on past each end. `("", "")` when too little matches to place them.
    """
    if not own_vdj or not source:
        return "", ""
    blocks = [b for b in difflib.SequenceMatcher(
        None, own_vdj, source, autojunk=False).get_matching_blocks() if b.size > 0]
    if not blocks or max(b.size for b in blocks) < min_overlap:
        return "", ""
    first, last = blocks[0], blocks[-1]
    # Where own_vdj[0] and own_vdj[-1] sit in the source, read off the outermost blocks.
    start = max(0, min(len(source), first.b - first.a))
    end = max(0, min(len(source), last.b + last.size + len(own_vdj) - last.a - last.size))
    return source[:start], source[end:]


def fill_ends(own_vdj, source, fill5, fill3):
    """The letters that complete a domain at each end, from one source.

    A fill must be a whole number of codons, or the amino acids past it read out of
    frame; the odd bases are dropped from the outer end. Both sources write a letter
    they took from a parent or a germline in lower case, so nothing is marked here.
    """
    prefix, suffix = overhang(own_vdj, source)
    if not fill5:
        prefix = ""
    if not fill3:
        suffix = ""
    prefix = prefix[len(prefix) % 3:]
    suffix = suffix[:len(suffix) - len(suffix) % 3]
    return prefix, suffix


def translate_marked(nucleotide):
    """Amino acids, with a residue in lower case where any base of its codon was.

    One filled base marks the whole residue. MiXCR reads a codon that mixes filled and
    read bases the other way and leaves it upper case, so the two differ on a fill that
    starts or ends inside a codon. `fill_ends` trims a fill to whole codons, which keeps
    the two in step wherever the regions are codon-aligned.
    """
    out = []
    for i in range(0, len(nucleotide) - 2, 3):
        codon = nucleotide[i:i + 3]
        residue = CODONS.get(codon.upper(), "X")
        out.append(residue.lower() if codon != codon.upper() else residue)
    return "".join(out)


def mixcr_id_of(entry):
    """The id MiXCR filed this domain's alignment under: the read id, and for an scFv
    read the side with it, because the trim wrote one record per domain."""
    if entry.get("construct") and entry.get("sideTag"):
        return entry["readId"] + SCFV_ID_SEP + entry["sideTag"]
    return entry["readId"]


# An scFv reference names each side's regions with its own prefix; a VH or VL part
# names them plain.
DOMAIN_SIDE_PREFIX = {"heavy": "H_", "light": "L_"}


def called_domain(entry):
    """The clone's domain as mitool cut it, FR1 to FR4 joined; empty where the read
    went into no variant.

    An imputed region's letters are the parent's, written in lower case, so a domain
    here can run past what the read itself reached. The borders are mitool's own, so a
    vector flank, a linker or the other half of an scFv never enters.
    """
    regions = (entry.get("parent") or {}).get("regionsNt") or {}
    if not regions:
        return ""
    prefix = "" if "FR1" in regions else DOMAIN_SIDE_PREFIX.get(
        SIDES.get(entry.get("observedChain", ""), ""), "")
    return "".join(regions.get(prefix + name, "") for name in REGIONS)


def impute_domains(annotations, germlines, fill5, fill3):
    """Complete each chain's domain where its read fell short of it.

    The letters come from the clone's own reference where it matched one, and from the
    germline of its V and J genes otherwise, which is what MiXCR's imputed export gives.
    They are written in lower case and kept apart from the regions the read produced:
    the observed sequence stays what every other column, the germline track and the AIRR
    rows describe, and clone identity is never built from a letter nobody read.
    """
    for entry in annotations:
        own = (entry.get("nt") or {}).get(WHOLE, "")
        if not own:
            continue
        prefix = suffix = ""
        source = ""
        # mitool marks a letter it took from the parent in lower case, as MiXCR does
        # for a germline one, so neither source needs marking here.
        reference = called_domain(entry)
        if reference:
            prefix, suffix = fill_ends(own, reference, fill5, fill3)
            source = REFERENCE_SOURCE
        if not prefix and not suffix:
            germline = germlines.get(mixcr_id_of(entry), "")
            # MiXCR writes its own lower case for a germline letter, so the fill keeps it.
            prefix, suffix = fill_ends(own, germline, fill5, fill3)
            source = GERMLINE_SOURCE if prefix or suffix else ""
        if not source:
            continue
        filled = prefix + own + suffix
        entry["ntImputed"] = filled
        entry["aaImputed"] = translate_marked(filled)
        entry["imputedNt"] = sum(1 for base in prefix + suffix if base.islower())
        entry["imputedFrom"] = source


def _longest_match_offset(window, own_vdj, min_overlap):
    """The offset that lines a read-coordinate string up with the block's own VDJRegion:
    `own[i]` is `window[i + offset]`. The two are the same molecule, so their longest
    shared run fixes it. None when too little is shared to trust."""
    if not own_vdj or not window:
        return None
    match = difflib.SequenceMatcher(
        None, own_vdj, window, autojunk=False
    ).find_longest_match(0, len(own_vdj), 0, len(window))
    return (match.b - match.a) if match.size >= min_overlap else None


# MiXCR's compact alignment: `seq1From|seq1To|seq1Size|seq2From|seq2To|mutations|score`
# (`Alignment.toCompactString`). seq1 is the germline, seq2 the read; mutations are in
# germline coordinates, encoded `([SDI])([ACGTN]?)(\d+)([ACGTN]?)` (MutationsUtil).
_MUT_RE = re.compile(r"([SDI])([ACGTNacgtn]?)([0-9]+)([ACGTNacgtn]?)")


def parse_alignment(value):
    """(germlineFrom, germlineTo, readFrom, readTo, mutations) or None. Each mutation
    is (type, germlinePosition, germlineBase, readBase)."""
    if not value or "|" not in value:
        return None
    parts = value.split("|")
    if len(parts) < 6:
        return None
    try:
        g0, g1, r0, r1 = int(parts[0]), int(parts[1]), int(parts[3]), int(parts[4])
    except ValueError:
        return None
    muts = [(m.group(1), int(m.group(3)), m.group(2).upper(), m.group(4).upper())
            for m in _MUT_RE.finditer(parts[5])]
    return (g0, g1, r0, r1, muts)


def alignment_germline_size(value):
    """The germline length a compact alignment was made against, or None."""
    parts = (value or "").split("|")
    try:
        return int(parts[2]) if len(parts) >= 6 else None
    except ValueError:
        return None


def _walk_alignment(read_len, alignment):
    """Step one gene's alignment in read order, yielding `(read_index, kind, germline_base)`.
    `kind` is "tpl" for a templated base, where `germline_base` is None at a match (germline
    equals the read) or the germline base at a substitution; "ins" for an inserted read base
    with no germline. A deletion is a germline base the read lacks: it advances the germline
    without a read position, so it yields nothing."""
    g0, g1, r0, r1, muts = alignment
    subs, dels, ins = {}, set(), {}
    for typ, pos, germ_base, _read_base in muts:
        if typ == "S":
            subs[pos] = germ_base
        elif typ == "D":
            dels.add(pos)
        elif typ == "I":
            ins[pos] = ins.get(pos, 0) + 1
    g, r = g0, r0
    while g < g1 and r < r1 and r < read_len:
        if ins.get(g, 0) > 0:
            ins[g] -= 1
            yield r, "ins", None
            r += 1
        elif g in dels:
            g += 1
        else:
            yield r, "tpl", subs.get(g)
            g += 1
            r += 1


def _fill_germline_from_alignment(germline, read, alignment):
    """Write one gene's germline over the read, in place (see `_walk_alignment`)."""
    for r, kind, germ_base in _walk_alignment(len(read), alignment):
        germline[r] = GERMLINE_GAP if kind == "ins" else (read[r] if germ_base is None else germ_base)


def reconstruct_germline_over_read(read, alignments):
    """The germline aligned to the read, from the V/D/J alignments. Positions no gene
    covers (the non-templated junction, flanks) stay `GERMLINE_GAP`. This is the path
    MiXCR's pretty-print uses, and it works across CDR3 where the feature-based
    germline export fails."""
    if not read:
        return ""
    germline = [GERMLINE_GAP] * len(read)
    found = False
    for value in alignments:
        alignment = parse_alignment(value)
        if alignment is not None:
            _fill_germline_from_alignment(germline, read, alignment)
            found = True
    return "".join(germline) if found else ""


def translate_germline(germline_nt):
    """The germline amino acids, codon by codon in frame with the block's VDJRegion.
    A codon holding a gap has no germline residue, so it stays a gap."""
    out = []
    for i in range(0, len(germline_nt) - 2, 3):
        codon = germline_nt[i:i + 3]
        out.append(GERMLINE_GAP if GERMLINE_GAP in codon
                   else CODONS.get(codon.upper(), "X"))
    return "".join(out)


# Segment markup ids, matching the mapping the export declares for the viewer
# (`SEGMENTS_MAPPING` in export-specs.lib.tengo): 1=V, 2=D, 3=J, 4=C.
SEGMENT_IDS = {"V": "1", "D": "2", "J": "3", "C": "4"}


def _templated_runs(read_len, alignment):
    """Read spans one gene templates, as `(start, end)` runs (see `_walk_alignment`). An
    insertion has no germline, so it breaks a run; a deletion yields nothing, so it does not."""
    runs = []
    cur = None
    for r, kind, _germ in _walk_alignment(read_len, alignment):
        if kind == "tpl":
            cur = [r, r + 1] if cur is None else [cur[0], r + 1]
        elif cur:
            runs.append(tuple(cur))
            cur = None
    if cur:
        runs.append(tuple(cur))
    return runs


def segments_from_alignments(read, genes, own_vdj, min_overlap=MIN_GERMLINE_NT_OVERLAP):
    """A V/D/J segments markup for the viewer, from the gene alignments, for when MiXCR's
    own markup is absent (its CDR3 window was not covered though V still aligned).

    `genes` is `[(name, alignment_string), ...]`. Each gene's longest templated run (its
    real body; a short spurious match past a long insertion is left out) is projected onto
    the block's own VDJRegion. The earliest span is stretched back to the region start,
    since FR1 is V. No span is stretched forward: an absent J leaves CDR3 and FR4 unlabelled,
    rather than painting them as V. Returns "" when nothing lines up.
    """
    if not read or not own_vdj:
        return ""
    # The read and the block's VDJRegion are the same sample, so the offset is found from
    # the read, not the germline (which breaks from the read at every mutation).
    offset = _longest_match_offset(read, own_vdj, min_overlap)
    if offset is None:
        return ""
    n = len(own_vdj)
    spans = []
    for name, alignment in genes:
        parsed = parse_alignment(alignment)
        if parsed is None:
            continue
        runs = _templated_runs(len(read), parsed)
        if not runs:
            continue
        start, end = max(runs, key=lambda run: run[1] - run[0])
        s, e = max(0, start - offset), min(n, end - offset)
        if e > s:
            spans.append([SEGMENT_IDS[name], s, e])
    if not spans:
        return ""
    spans.sort(key=lambda span: span[1])
    spans[0][1] = 0
    return encode_markup((seg_id, s, e - s) for seg_id, s, e in spans)


def read_anarci(path):
    """Numbering by record id, for one bucket. The best-scoring domain wins."""
    numbering = {}
    if path is None or not pathlib.Path(path).exists():
        return numbering
    with open(path, newline="") as handle:
        rows = list(csv.reader(handle))
    if len(rows) < 2:
        return numbering
    header = rows[0]
    labels = position_columns(header)
    first = len(header) - len(labels)
    score_at = header.index("score") if "score" in header else None
    start_at = header.index("seqstart_index") if "seqstart_index" in header else None
    # ANARCI tells kappa (K) from lambda (L) here, even though it numbers both in
    # the one KL file. It is the only kappa/lambda call the amino-acid path has.
    type_at = header.index("chain_type") if "chain_type" in header else None
    for row in rows[1:]:
        if not row:
            continue
        record = row[0]
        score = float(row[score_at]) if score_at is not None and row[score_at] else 0.0
        if record in numbering and numbering[record]["score"] >= score:
            continue
        numbering[record] = {
            "score": score,
            "residues": row[first:],
            # Where the domain starts inside the protein ANARCI was given, which
            # is what maps a residue back to its codon.
            "start": int(row[start_at]) if start_at is not None and row[start_at] else 0,
            "chainType": row[type_at] if type_at is not None and row[type_at] else "",
        }
    return {
        k: (labels, v["residues"], v["score"], v["start"], v["chainType"])
        for k, v in numbering.items()
    }


def read_fasta(path):
    if path is None or not pathlib.Path(path).exists():
        return {}
    out, name, chunks = {}, None, []
    for line in pathlib.Path(path).read_text().splitlines():
        if line.startswith(">"):
            if name is not None:
                out[name] = "".join(chunks)
            name, chunks = line[1:].split()[0], []
        elif name is not None:
            chunks.append(line.strip())
    if name is not None:
        out[name] = "".join(chunks)
    return out


def codon_reader(nucleotide, frame):
    """The three bases behind residue `i` of the protein for this frame."""
    strand = nucleotide if frame < 3 else nucleotide.translate(COMPLEMENT)[::-1]
    offset = frame % 3

    def codon(i):
        at = offset + 3 * i
        return strand[at : at + 3]

    return codon


# MIXCR_FIELDS the main pass exports for many-reads sets only.
MANY_READS_MIXCR_FIELDS = ("cdr3Begin", "cdr3End")

def require_columns(header, needed, what):
    """Stops with one line naming the columns of `needed` that MiXCR's `what` table
    lacks, and the header it has: a renamed column would otherwise read as empty."""
    missing = [name for name in needed if name not in header]
    if missing:
        sys.exit("MiXCR's %s table lacks %s; its header: %s"
                 % (what, ", ".join(missing), " ".join(header)))


# MiXCR writes this in place of a sequence for a feature its alignment does not place.
NOT_COVERED = "region_not_covered"

IMPUTED_COLUMNS = ("descrsR1", "nSeqImputedVDJRegion")


def read_imputed(path):
    """Per read id, the domain MiXCR filled from germline, or nothing where it could
    not place one. A read that aligned under floating boundaries can fail to align
    under the rigid ones this table comes from, so a missing id is normal."""
    if path is None or not pathlib.Path(path).exists():
        return {}
    with open(path, newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    if not rows:
        return {}
    header = rows[0]
    require_columns(header, IMPUTED_COLUMNS, "imputed alignment")
    at_id, at_seq = (header.index(c) for c in IMPUTED_COLUMNS)
    out = {}
    for row in rows[1:]:
        if len(row) <= max(at_id, at_seq):
            continue
        sequence = row[at_seq]
        if sequence and sequence != NOT_COVERED:
            out[row[at_id]] = sequence
    return out


def read_mixcr(path, many_reads=False):
    """Per read id, the MIXCR_FIELDS of the main pass. The many-reads fields are asked
    for only by a many-reads set, since the export writes them only then. A header
    without a field it should have stops the run."""
    if path is None or not pathlib.Path(path).exists():
        return {}
    with open(path, newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    if not rows:
        return {}
    header = rows[0]
    optional = () if many_reads else MANY_READS_MIXCR_FIELDS
    require_columns(header, [column for name, column in MIXCR_FIELDS.items()
                             if name not in optional],
                    "alignment")
    if len(rows) < 2:
        return {}
    where = {name: header.index(column) for name, column in MIXCR_FIELDS.items()
             if column in header}

    # The segments markup and the window nucleotides it is measured on, matched by
    # prefix because MiXCR renames the window feature in the header.
    seg_col = next((c for c in header if c.startswith(MIXCR_SEGMENTS_PREFIX)), None)
    if seg_col is not None:
        where["mixcrSegmentsNt"] = header.index(seg_col)
        window = seg_col[len(MIXCR_SEGMENTS_PREFIX):]
        vdj_col = "nSeq" + window
        if vdj_col in header:
            where["mixcrVdjNt"] = header.index(vdj_col)

    for name, (prefix, feature) in MIXCR_PARAM_FIELDS.items():
        column = prefix + feature
        if column in header:
            where[name] = header.index(column)
    missing = [name for name in MIXCR_PARAM_FIELDS if name not in where]
    if missing:
        # A parameterised header did not match the "field" + "feature" form. The
        # block still runs without those columns; this names the real headers so
        # the feature strings can be corrected without guessing.
        print("mutation fields not found: %s; MiXCR headers: %s"
              % (", ".join(missing), ", ".join(header)), file=sys.stderr)

    out = {}
    for row in rows[1:]:
        if not row:
            continue
        record = {name: row[i] if i < len(row) else "" for name, i in where.items()}
        # `descrsR1` carries the FASTA header, which is the sequence id.
        key = record["id"].split()
        if key:
            out[key[0]] = record
    return out


# What the constant-boundary align gives that the domain-trimmed main align cannot: the C
# gene, its allele, and the isotype. By the read id (descrsR1), the same id both aligns use.
_CONSTANT_FIELDS = {"cGene": "bestCGene", "cHit": "bestCHit", "isotype": "isotypePrimary"}


def read_constant(path, fields=None, keep_empty=False):
    """Per read id, the `fields` (name to MiXCR column) of the C-boundary pass; by default
    C gene, C hit and isotype. A read with none of them is left out: its 3' tail is not a
    real constant region, which is the honest answer. `keep_empty` keeps every field,
    empty or not, for the frame flags. A header without the read id or one of the
    fields stops the run."""
    fields = fields or _CONSTANT_FIELDS
    out = {}
    if path is None or not pathlib.Path(path).exists():
        return out
    with open(path, newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    if not rows:
        return out
    header = rows[0]
    require_columns(header, ["descrsR1"] + list(fields.values()), "constant-region")
    if len(rows) < 2:
        return out
    id_at = header.index("descrsR1")
    where = {name: header.index(col) for name, col in fields.items() if col in header}
    for row in rows[1:]:
        if not row or id_at >= len(row):
            continue
        key = row[id_at].split()
        if keep_empty:
            record = {name: row[i] if i < len(row) else "" for name, i in where.items()}
        else:
            record = {name: row[i] for name, i in where.items()
                      if i < len(row) and row[i] not in ("", "-")}
        if key and record:
            out[key[0]] = record
    return out


# MiXCR's frame flags and the positions their guard needs, from the constant pass on the
# full consensus (many-reads sets only).
_FRAME_FIELDS = {"oof": "isOOFVDJRegionInFrame", "stops": "hasStopsInVDJRegionInFrame",
                 **{name: MIXCR_FIELDS[name]
                    for name in ("cdr3Begin", "cdr3End", "vAlignment", "jAlignment")}}


# trim.py keeps a few codons past each end of the numbered domain, so MiXCR aligns V from
# its start and J to its end while the constant-region tail that derails V is gone.
MARGIN_NT = 9


def domain_nt_span(frame, start, residues):
    """The nucleotides the numbered domain spans on the strand, as (first, last).

    The protein ANARCI numbered begins at nucleotide `frame % 3`; its residue `i` is the
    codon at `offset + 3 * i`. The domain runs from `start` for as many residues as number."""
    count = sum(1 for r in residues if not _is_gap(r))
    offset = frame % 3
    return offset + 3 * start, offset + 3 * (start + count)


def cut_offset(pick):
    """Where trim.py's cut, the main pass's input, starts on the consensus; -1 without a
    numbering or for a cut on the reverse strand, whose positions don't map back."""
    if pick is None:
        return -1
    _bucket, frame, (_labels, residues, _score, start, _chain_type), _ = pick
    if frame >= 3:
        return -1
    return max(0, domain_nt_span(frame, start, residues)[0] - MARGIN_NT)


def frame_state(record):
    """MiXCR's verdict on VDJRegionInFrame: "oof" (out of frame), "stop" (in frame with
    a stop codon), "pass", or "unknown" (not covered, or no alignment)."""
    oof = (record or {}).get("oof", "")
    if oof == "true":
        return "oof"
    if oof == "false":
        return "stop" if record.get("stops") == "true" else "pass"
    return "unknown"


def _position(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def frame_flag_counts(full, main_hit, offset, settings):
    """Whether MiXCR's frame flag on the full consensus is about the block's domain:
    only when its CDR3 is where the main pass put it, within `cdr3_shift` nt at either
    end once the main pass's input (the domain cut, `offset` nt into the consensus) is
    placed back on it, and its J starts at most `j_gap` nt after its V ends (else it
    aligned a second copy downstream). Without a main hit, its CDR3 positions or a
    forward-strand cut there is nothing to compare, and the flag does not count."""
    v, j = parse_alignment(full.get("vAlignment", "")), parse_alignment(full.get("jAlignment", ""))
    if v is not None and j is not None and j[2] - v[3] > settings.j_gap:
        return False
    if not main_hit or offset < 0:
        return False
    tb, te = _position(main_hit.get("cdr3Begin")), _position(main_hit.get("cdr3End"))
    fb, fe = _position(full.get("cdr3Begin")), _position(full.get("cdr3End"))
    if any(x is None or x < 0 for x in (tb, te, fb, fe)):
        return False
    return (abs(fb - tb - offset) <= settings.cdr3_shift
            and abs(fe - te - offset) <= settings.cdr3_shift)


def constant_side(record):
    """The side a constant call belongs to, by its C gene's locus, or None."""
    gene = record.get("cGene", "").upper()
    if gene.startswith("IGH"):
        return "heavy"
    if gene.startswith(("IGK", "IGL")):
        return "light"
    return None


def translate(nucleotide):
    return "".join(
        CODONS.get(nucleotide[i : i + 3].upper(), "X")
        for i in range(0, len(nucleotide) - 2, 3)
    )


def stop_region(entry):
    """The first region holding a stop codon, or "" where there is none.

    Each region's nucleotide is the codons behind its numbered residues, so it
    translates in frame on its own. Without nucleotide the residues are all
    there is to look at.
    """
    bases = entry.get("nt") or {}
    amino = entry.get("aa") or {}
    for region in REGIONS:
        protein = translate(bases[region]) if bases.get(region) else amino.get(region, "")
        if "*" in protein:
            return region
    return ""


def domain_complete(entry):
    """A domain that reaches FR4. A read that stops before it cannot be expressed
    as it stands, whatever else it carries."""
    amino = entry.get("aa") or {}
    return bool(amino.get("CDR3")) and bool(amino.get("FR4"))


def region_status(entry):
    """The value of the Regions column. "Truncated" where the domain numbered but
    FR1 or FR4 is clipped: CDR3 and the genes are sound, the VDJRegion is not
    whole. A read that failed to number at all keeps its status."""
    if entry.get("status") != STATUS_ANNOTATED:
        return entry.get("status", "")
    amino = entry.get("aa") or {}
    if len(amino.get("FR1", "")) < MIN_FR1 or len(amino.get("FR4", "")) < MIN_FR4:
        return "Truncated"
    return STATUS_ANNOTATED


def reverse_complement(bases):
    return bases.translate(COMPLEMENT)[::-1]


def read_flanks(nucleotide, frame, vdj_nt):
    """The read nucleotides outside the domain, as `(5', 3')`, or None when the domain is
    not placed. The VDJRegion is a run of the read's codons on the numbered strand, so it is
    a substring of that strand; what comes before it is the 5' leader (signal peptide or
    vector), what comes after is the 3' tail (usually the constant region)."""
    if not nucleotide or not vdj_nt:
        return None
    strand = nucleotide if frame < 3 else reverse_complement(nucleotide)
    at = find_sequence(strand, vdj_nt)
    if at < 0:
        return None
    return at, len(strand) - at - len(vdj_nt)


def mixed_positions(target, reads):
    """How many positions of `target` carry a second peak, or None where no read
    shows `target` to look at. `target` is the CDR3 or the whole domain nucleotide.

    `reads` are the trimmed reads behind the sequence, each with the indexes of
    its mixed calls. A position counts only when every read that covers `target`
    shows a second peak there: noise rarely repeats at the same spot in two
    reactions, and a second molecule does.
    """
    if not target:
        return None
    found = []
    for read in reads:
        bases, mixed = read["bases"], set(read["mixed"])
        at = find_sequence(bases, target)
        if at >= 0:
            found.append({i for i in range(len(target)) if at + i in mixed})
            continue
        at = find_sequence(reverse_complement(bases), target)
        if at >= 0:
            last = len(bases) - 1
            found.append({i for i in range(len(target)) if last - (at + i) in mixed})
    if not found:
        return None
    return len(set.intersection(*found))


def pick_frame(seq_id, by_bucket):
    """The frame and bucket ANARCI numbered best.

    Six frames go in and at most one is a variable domain, so the winner is the
    frame the sequence is actually in. That is the reading frame decided by
    shape rather than by a reference.
    """
    best = None
    for bucket, numbering in by_bucket.items():
        for frame in range(6):
            found = numbering.get("%s|%d" % (seq_id, frame))
            if found is None:
                continue
            if best is None or found[2] > best[3]:
                best = (bucket, frame, found, found[2])
    return best


def domain_score(candidate_id, by_bucket, scheme):
    """Whether the candidate numbers a whole domain, and how many residues number."""
    best = pick_frame(candidate_id, by_bucket)
    if best is None:
        return False, 0
    bucket, _, (labels, residues, _, start, _), _ = best
    amino, _ = build_regions(labels, residues, REGION_RANGES[scheme][BUCKET_TABLE[bucket]],
                             None, start)
    return domain_complete({"aa": amino}), sum(len(v) for v in amino.values())


def _domain_extent(numbering, scheme, bucket):
    """Where a numbered domain ends in the protein, and whether it is whole.

    The end is `seqstart_index` plus the residues the domain placed, so two
    domains' spans can be tested for overlap. Whole means FR1 through FR4, the
    same bar a single chain must clear."""
    labels, residues, _score, start, _chain = numbering
    amino, _ = build_regions(
        labels, residues, REGION_RANGES[scheme][BUCKET_TABLE[bucket]], None, start)
    return start + len(amino.get(WHOLE, "")), domain_complete({"aa": amino})


def scfv_split(seq_id, by_bucket, scheme):
    """The variable domains a read carries, as picks in read order.

    One pick is the single best frame, exactly as `pick_frame` finds it, so a
    normal single-chain read is unchanged. Two picks mean an scFv: a heavy and a
    light domain ANARCI numbered in the one reading frame, on disjoint spans, each
    whole. The picks are ordered by where they sit in the read, so the linker is
    the gap between them. Each pick has `pick_frame`'s shape
    `(bucket, frame, numbering, score)`.

    The guards are deliberate: opposite sides (a heavy with a light, not two of a
    kind), each a whole domain, and no overlap. A truncated or doubtful second
    call falls back to a single chain rather than inventing a pair."""
    best = pick_frame(seq_id, by_bucket)
    if best is None:
        return []
    bucket, frame, _numbering, _score = best
    side = SIDES.get(bucket)
    other = None
    for other_bucket, by_record in by_bucket.items():
        if SIDES.get(other_bucket) in (None, side):
            continue
        found = by_record.get("%s|%d" % (seq_id, frame))
        if found is not None and (other is None or found[2] > other[2][2]):
            other = (other_bucket, frame, found, found[2])
    if other is None:
        return [best]

    picks = sorted([best, other], key=lambda pick: pick[2][3])
    first_end, first_whole = _domain_extent(picks[0][2], scheme, picks[0][0])
    _second_end, second_whole = _domain_extent(picks[1][2], scheme, picks[1][0])
    if not (first_whole and second_whole):
        return [best]
    if first_end > picks[1][2][3]:  # the first domain runs into the second: not a clean pair
        return [best]
    return picks


def choose_candidate(sequence, by_bucket, scheme):
    """Keep whichever of the merge and the single reads numbers best.

    A merge can break a frame neither read had, and a fallback picked by length
    can be the worse read. A whole domain wins; among whole domains the merge
    does, since two reads vouch for it; otherwise the most residues numbered.
    Returns the id the numbering and the nucleotide are read under.
    """
    options = [sequence] + sequence.get("alternatives", [])
    if len(options) == 1:
        return sequence["id"]

    def rank(option):
        complete, numbered = domain_score(option["id"], by_bucket, scheme)
        return (complete, complete and option.get("source") == "merged", numbered)

    winner = max(options, key=rank)
    if winner is sequence:
        return sequence["id"]
    was = "The merge" if sequence.get("source") == "merged" else "The %s read" % sequence.get("source")
    sequence.update({k: winner[k] for k in ("source", "reads", "length", "meanQuality",
                                             "qualityScale")})
    sequence.pop("mismatches", None)
    sequence["reason"] = "%s numbered less of the domain than the %s read" % (was, winner["source"])
    return winner["id"]


def merge_key(entry, candidate_id):
    """What makes two consensuses one entry: the same V gene, J gene and CDR3
    nucleotides. A consensus without an annotated CDR3 stands alone."""
    cdr3 = (entry.get("nt") or {}).get("CDR3", "")
    if entry.get("status") == STATUS_ANNOTATED and cdr3:
        return (entry.get("vGene", ""), entry.get("jGene", ""), cdr3)
    return ("", "", "#" + candidate_id)


def merge_candidates(members):
    """A many-reads well's consensuses merged into entries: reads summed, productive
    if any member is, shown by its largest productive member (else its largest).
    `members` come most reads first; entries keep that order, most reads first."""
    by_key = {}
    for member in members:
        entry = by_key.setdefault(member["key"], {"key": member["key"], "side": member["side"],
                                                  "reads": 0, "members": []})
        entry["reads"] += member["reads"]
        entry["members"].append(member)
    entries = sorted(by_key.values(), key=lambda e: -e["reads"])
    for entry in entries:
        productive = [m for m in entry["members"] if m["productive"]]
        entry["productive"] = bool(productive)
        entry["shown"] = max(productive or entry["members"], key=lambda m: m["reads"])
    return entries


def call_entry(entries, side, side_reads, settings):
    """A side's call and why it fails, as (entry, reasons). The candidate is the side's
    productive entry with the most reads; it is called when it holds at least
    `min_share` of the side's reads and the next productive entry has under `max_ratio`
    of its reads. With no productive entry, the side shows its largest entry and that
    entry's own reason."""
    own = [e for e in entries if e["side"] == side]
    productive = [e for e in own if e["productive"]]
    if not productive:
        return own[0], [own_reason(own[0]["shown"])]
    call = productive[0]
    reasons = []
    second = productive[1]["reads"] if len(productive) > 1 else 0
    if second / call["reads"] >= settings.max_ratio:
        reasons.append(COMPETING)
    if (call["reads"] / side_reads if side_reads else 0.0) < settings.min_share:
        reasons.append(LOW_SHARE)
    if settings.min_reads and call["reads"] < settings.min_reads:
        reasons.append(FEW_READS)
    return call, reasons


def own_reason(member):
    """Why a consensus isn't productive, as a well reason: MiXCR's frame or stop verdict,
    else no numbered domain, else a domain cut short."""
    annotated = member["entry"]
    if member["failure"]:
        return member["failure"]
    if annotated.get("status") != STATUS_ANNOTATED:
        return "Annotation failed"
    return "Incomplete domain"


def consensus_rows(entries, shown, side_reads):
    """Every entry of a many-reads side, for the side panel: the one the row shows is
    Main, the rest Other."""
    rows = []
    for entry in entries:
        member = entry["shown"]
        annotated = member["entry"]
        total = side_reads.get(entry["side"], 0)
        rows.append({
            "type": "Main" if entry is shown else "Other",
            "chain": member["locus"] or "",
            "side": entry["side"] or "",
            "vGene": annotated.get("vGene", ""),
            "jGene": annotated.get("jGene", ""),
            "cdr3Aa": (annotated.get("aa") or {}).get("CDR3", ""),
            "reads": entry["reads"],
            "share": round(entry["reads"] / total, 3) if total else None,
            "productive": "yes" if entry["productive"] else "no",
            "frameshift": member["frameshift"],
            "regionStatus": annotated.get("regionStatus", annotated.get("status", "")),
            "consensuses": len(entry["members"]),
            "key": list(entry["key"]),
        })
    return rows


def mark_other_chain(annotations, sequences, share):
    """A set whose file names give the chain: in each file, a consensus of the other
    chain that is the main consensus of the well's other file, called or not, or the
    largest consensus of that file's side, is that file's chain leaking in and gets
    `partnerChain`. Any other consensus of the other
    chain with at least `share` of the called chain's reads gets `otherChain`, and so
    does the file's sequence, for the warning."""
    counted = {s["id"]: s.get("sideCounted") or 0 for s in sequences}
    by_well = {}
    for entry in annotations:
        if entry.get("consensusList") is not None:
            by_well.setdefault((entry["plate"], entry["well"]), []).append(entry)
    for entries in by_well.values():
        mains = {e["id"]: next((r for r in e["consensusList"] if r["type"] == "Main"), None)
                 for e in entries}
        for entry in entries:
            main, total = mains[entry["id"]], counted.get(entry["id"], 0)
            if main is None:
                continue
            partner = set()
            for other in entries:
                main_other = mains[other["id"]]
                if other is entry or main_other is None:
                    continue
                partner.add(tuple(main_other["key"]))
                same_side = [r for r in other["consensusList"] if r["side"] == main_other["side"]]
                partner.add(tuple(max(same_side, key=lambda r: r["reads"])["key"]))
            for row in entry["consensusList"]:
                if row["side"] == main["side"]:
                    continue
                if tuple(row["key"]) in partner:
                    row["partnerChain"] = True
                elif total and row["reads"] >= share * total:
                    row["otherChain"] = True
                    entry["otherChain"] = True


def mark_other_wells(annotations):
    """Each listed consensus's other wells with the same entry (V gene, J gene, CDR3
    nucleotides): where it is the call, and where it is listed but not called."""
    called, listed = {}, {}
    for entry in annotations:
        where = " ".join(p for p in (entry["plate"], entry["well"]) if p)
        is_call = not entry.get("callReasons")
        for row in entry.get("consensusList") or ():
            found = called if is_call and row["type"] == "Main" else listed
            found.setdefault(tuple(row["key"]), set()).add(where)
    for entry in annotations:
        own = " ".join(p for p in (entry["plate"], entry["well"]) if p)
        for row in entry.get("consensusList") or ():
            key = tuple(row.pop("key"))
            calls = called.get(key, set())
            row["alsoCalledIn"] = sorted(calls - {own})
            row["alsoPresentIn"] = sorted(listed.get(key, set()) - calls - {own})


# What the side panel reads of each sequence.
CONSENSUS_FIELDS = ["id", "plate", "well", "declaredChain", "sideTag", "namedSide",
                    "callReasons", "consensusList"]


def write_consensuses(path, annotations):
    pathlib.Path(path).write_text(json.dumps(
        [{f: e[f] for f in CONSENSUS_FIELDS if f in e} for e in annotations],
        separators=(",", ":")))


# A sequence is one plate, one well, one chain. The same key the p-frame axis uses.
def sequence_key(entry):
    # The side keeps an scFv read's two domains apart: they share a plate, well and
    # declared chain. A single-chain entry has no side, so its key is unchanged.
    parts = [entry["plate"], entry["well"], entry["declaredChain"]]
    if entry.get("sideTag"):
        parts.append(entry["sideTag"])
    return "|".join(parts)


def sequence_reason(entry, sequence):
    """The first reason this chain on its own fails or gets a warning, or "Passed"."""
    if sequence.get("source") == "none":
        return (entry.get("callReasons") or ["Low read quality"])[0]
    if not entry.get("observedChain"):
        return "Annotation failed"
    failed, warning = chain_reasons(entry)
    reasons = ([r for r in FAILED_REASONS if r in failed]
               + [r for r in WARNING_REASONS if r in warning])
    return reasons[0] if reasons else PASSED


# Per-sequence values of a many-reads set (nanopore), after the merge: the call's reads,
# its share of its side of the well, the entries on that side, the files pooled, the
# side's counted reads and the well's reads before any was dropped.
MANY_READS_FIELDS = ["readSupport", "callShare", "consensuses", "filesMerged", "sideCounted",
                     "totalReads"]


def blank_none(value):
    return "" if value is None else value


def write_sequences(path, annotations, sequences, properties, extra=(), regions=(WHOLE,)):
    """One row per sequence, flat, ready for xsv to turn into p-columns."""
    by_id = {m["id"]: m for m in sequences}
    names = [p["name"] for p in properties]
    header = (
        ["sequenceKey", "plate", "well", "detectedChain", "chain", "qcReason", "pairStatus", "pairedWith", "chainMismatch",
         "source", "length", "meanQuality", "qualityScale", "mismatches", "extraReads",
         *MANY_READS_FIELDS,
         "note", "regionStatus", "observedChain", "frame", "productive", "frameshift", "stopRegion",
         "mixedPositions", "flank5Nt", "flank3Nt", "unusualFlank",
         "vGene", "dGene", "jGene", "vHit", "dHit", "jHit",
         "mixcrChains", "vAlignment"]
        + MIXCR_EXTRA_COLUMNS
        + ["aa_%s" % f for f in FEATURES]
        + ["nt_%s" % f for f in FEATURES]
        + [part % name for name in extra for part in ("aa_%s", "nt_%s")]
        + (["imputedNt", "imputedFrom"] if IMPUTED in extra else [])
        + ["prop_%d" % i for i in range(len(names))]
    )

    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        for entry in annotations:
            sequence = by_id.get(entry["id"], {})
            amino = entry.get("aa", {})
            bases = entry.get("nt", {})
            writer.writerow(
                [sequence_key(entry), entry["plate"], entry["well"], detected_chain(entry),
                 entry["declaredChain"], sequence_reason(entry, sequence),
                 entry.get("pairStatus", ""), entry.get("pairedWith", ""),
                 "yes" if entry.get("chainMismatch") else "",
                 sequence.get("source", ""), sequence.get("length", ""),
                 sequence.get("meanQuality", ""), sequence.get("qualityScale", ""),
                 sequence.get("mismatches") if sequence.get("mismatches") is not None else "",
                 sequence.get("extraReads", ""),
                 # Many-reads forms only (nanopore); empty for the others.
                 *(blank_none(sequence.get(f)) for f in MANY_READS_FIELDS),
                 sequence.get("reason", ""),
                 entry.get("regionStatus", entry.get("status", "")), entry.get("observedChain", ""),
                 entry.get("frame", ""), entry.get("productive", ""),
                 entry.get("frameshift", ""),
                 entry.get("stopRegion", ""), entry.get("mixedPositions", ""),
                 entry.get("flank5Nt", ""), entry.get("flank3Nt", ""),
                 entry.get("unusualFlank", ""),
                 entry.get("vGene", ""), entry.get("dGene", ""),
                 entry.get("jGene", ""), entry.get("vHit", ""),
                 entry.get("dHit", ""), entry.get("jHit", ""),
                 entry.get("mixcrChains", ""),
                 entry.get("vAlignment", "")]
                + [entry.get(c, "") for c in MIXCR_EXTRA_COLUMNS]
                + [amino.get(f, "") for f in FEATURES]
                + [bases.get(f, "") for f in FEATURES]
                + extra_cells(entry, extra, regions)
                + ([entry.get("imputedNt", ""), entry.get("imputedFrom", "")]
                   if IMPUTED in extra else [])
                # The sheet measures a well, so both chains of one well carry it.
                + [property_value(p["values"], entry["plate"], entry["well"]) or "" for p in properties]
            )


# Which side of the clone a chain class sits on. For a T-cell receptor the
# heavy side is beta or delta and the light side alpha or gamma.
SIDES = {"H": "heavy", "B": "heavy", "D": "heavy",
         "KL": "light", "A": "light", "G": "light"}

# Mirrored on both sides of a clone. Identity stays unprefixed. The germline and
# mutation fields after jHit are the mixcr-clonotyping per-clone columns: C gene
# and isotype, whether the chain is productive, and the somatic hypermutation of
# V and J. A light chain has no isotype, so it stays empty there.
PER_SIDE = ["chain", "fileChain", "source", "length", "meanQuality", "regionStatus",
            "vGene", "dGene", "jGene", "vHit", "dHit", "jHit",
            "cGene", "cHit", "isotype", "productiveFlag",
            "vNtMutCount", "vNtMutRate", "vAaMutCount", "vAaMutRate",
            "jNtMutCount", "jNtMutRate", "jAaMutCount", "jAaMutRate",
            "nMutations", "nAaMutCDR", "nAaMutFWR", "fractionCDRMutations",
            "cdr3LenNt", "cdr3LenAa", "vjJunctionLen", "vdJunctionLen",
            "djJunctionLen", "totalAddedNt", "flank5Nt", "flank3Nt", "unusualFlank",
            "segmentsNt", "germlineNt", "germlineAa"]

# The viewer keeps one mismatch track per chain and alphabet, so a clone with a
# reference call shows the reference in the germline column. Only the column swaps:
# the annotation keeps both, and AIRR keeps the germline.
REFERENCE_TRACK = {"germlineNt": "referenceNt", "germlineAa": "referenceAa"}


def sides_found(annotations):
    """The sides of a clone that any sequence in the set reads as.

    The tables and the export carry columns only for these, so a heavy-only
    plate has no light columns at all. Where nothing was numbered there is no
    evidence either way, and both sides stay.
    """
    seen = {SIDES.get(e.get("observedChain", "")) for e in annotations if not e.get("straySide")}
    found = [side for side in ("heavy", "light") if side in seen]
    return found or ["heavy", "light"]


def pair_columns(extra=()):
    cols = []
    for side in ("heavy", "light"):
        cols += ["%s_%s" % (side, f) for f in PER_SIDE]
        cols += ["%s_aa_%s" % (side, f) for f in FEATURES]
        cols += ["%s_nt_%s" % (side, f) for f in FEATURES]
        for name in extra:
            cols += ["%s_aa_%s" % (side, name), "%s_nt_%s" % (side, name)]
    return cols


def _side_value(field, entry, sequence):
    """One scalar of a side, by its name in PER_SIDE. Most fields come straight
    from the annotation; a few read the sequence it was built from."""
    if field == "chain":
        return detected_chain(entry)
    if field == "fileChain":
        return entry.get("declaredChain", "")
    if field in ("source", "length", "meanQuality"):
        return sequence.get(field, "")
    if field == "regionStatus":
        return entry.get("status", "")
    if field in REFERENCE_TRACK:
        return entry.get(REFERENCE_TRACK[field]) or entry.get(field, "")
    return entry.get(field, "")


def extra_cells(entry, extra, regions):
    """The side's extra sequences, in the order pair_columns() names them: amino acid
    then nucleotide, for each of `extra`."""
    cells = []
    for name in extra:
        if name == SPAN:
            cells += [assembled(entry, "aa", regions), assembled(entry, "nt", regions)]
        else:
            cells += [(entry or {}).get("aaImputed", ""), (entry or {}).get("ntImputed", "")]
    return cells


def side_cells(entry, by_id, extra=(), regions=(WHOLE,)):
    """One side of a clone, flat: its facts, then every region twice over.

    The scalars follow PER_SIDE position for position, so the header
    pair_columns() writes stays aligned with the values here.
    """
    if not entry:
        return ([""] * len(PER_SIDE) + [""] * (2 * len(FEATURES))
                + [""] * (2 * len(extra)))
    sequence = by_id.get(entry["id"], {})
    amino = entry.get("aa", {})
    bases = entry.get("nt", {})
    cells = [_side_value(f, entry, sequence) for f in PER_SIDE]
    return (cells + [amino.get(f, "") for f in FEATURES] + [bases.get(f, "") for f in FEATURES]
            + extra_cells(entry, extra, regions))


def candidate_pairings(annotations):
    """Every (heavy, light) a clone could be, one entry per candidate pairing.

    Where a side has more than one candidate the clone is already Ambiguous,
    and each combination is carried rather than one of them chosen. Showing one
    and dropping the rest would hide the very thing the status reports.

    An scFv read's two domains are grouped by the read, not the clone: two scFv
    reads in one well are two known pairs, and crossing them would invent two more.
    """
    groups = {}
    for entry in annotations:
        if not counts_as_chain(entry):
            continue
        key = ("read", entry["id"]) if entry.get("construct") else ("clone", entry.get("pairKey", ""))
        groups.setdefault(key, []).append(entry)

    out = []
    for members in groups.values():
        heavies = [m for m in members if SIDES.get(m.get("observedChain", "")) == "heavy"]
        lights = [m for m in members if SIDES.get(m.get("observedChain", "")) == "light"]
        if not heavies and not lights:
            continue
        for heavy in heavies or [None]:
            for light in lights or [None]:
                out.append({
                    "plate": members[0]["plate"],
                    "well": members[0]["well"],
                    "status": (heavy or light).get("pairStatus", ""),
                    "heavy": heavy,
                    "light": light,
                })
    return out


def write_pairs(path, annotations, sequences, verdicts=(), extra=(), regions=(WHOLE,)):
    """One row per pair: its two chains, side by side.

    R18 asks for the clone to be what goes forward rather than its parts.
    A group with only one side still gets a row, with that side filled — the
    other half is missing, which is a fact about the clone, not a reason to
    leave it out.
    """
    by_id = {m["id"]: m for m in sequences}
    by_well = {(w["plate"], w["well"]): w for w in verdicts}
    header = ["pairId", "plate", "well", "pairStatus", "qcReason"] + pair_columns(extra)
    used = set()

    def unique(key):
        candidate, n = key, 1
        while candidate in used:
            n += 1
            candidate = "%s#%d" % (key, n)
        used.add(candidate)
        return candidate

    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        for pairing in candidate_pairings(annotations):
            key = "|".join([pairing["plate"], pairing["well"]])
            writer.writerow(
                [unique(key), pairing["plate"], pairing["well"], pairing["status"],
                 by_well.get((pairing["plate"], pairing["well"]), {}).get("reason", "")]
                + side_cells(pairing["heavy"], by_id, extra, regions)
                + side_cells(pairing["light"], by_id, extra, regions)
            )


def summarise(values):
    """What a set of numbers can honestly be reduced to.

    R14 says the right summary depends on what was measured, and nothing in the
    data says whether a reading is a titre, a count or a date. So all four are
    carried and the scientist turns on the one that fits.
    """
    numbers = []
    for v in values:
        try:
            numbers.append(float(v))
        except (TypeError, ValueError):
            return None
    if not numbers:
        return None
    numbers.sort()
    middle = len(numbers) // 2
    median = (numbers[middle] if len(numbers) % 2
              else (numbers[middle - 1] + numbers[middle]) / 2)
    return {
        "min": numbers[0],
        "median": round(median, 4),
        "max": numbers[-1],
        "mean": round(sum(numbers) / len(numbers), 4),
    }


def primary_value(values, ptype):
    """The one representative value per property, of its own type.

    A number is reduced to the mean of its wells, which equals the value when
    there is a single well. A label shows the agreed value, or the distinct
    values joined when the wells differ.
    """
    if not values:
        return ""
    if ptype in ("Long", "Double"):
        summary = summarise(values)
        return summary["mean"] if summary else ""
    distinct = []
    for v in values:
        if v not in distinct:
            distinct.append(v)
    return " / ".join(distinct)


def property_value(values, plate, well):
    """A clone's value for a property, by any key the UI may have written.

    The UI (`propertyKey` in the model) keys on plate and well together only when
    the files carry a real plate, and on the within-file id alone otherwise. So
    both forms are tried. This is safe because a bare-id key exists only when
    there is no real plate: in that case there is one plate (or synthesised file
    labels, which the plate-and-well form never matches), so the id-alone form
    cannot pull one plate's value onto another plate's clone.
    """
    v = values.get(plate + "\u0000" + well)
    if v is None:
        v = values.get(well)
    return v


def clone_columns(properties, extra=()):
    cols = ["cloneId", "wells", "wellCount", "pairStatus", "qcVerdict", "qcReason"] + pair_columns(extra)
    for i, prop in enumerate(properties):
        cols += ["prop_%d_value" % i, "prop_%d_values" % i, "prop_%d_disagrees" % i]
        # Only a number is summarised, matching the column specs; a label gets none.
        if prop.get("type") in ("Long", "Double"):
            cols += ["prop_%d_%s" % (i, s) for s in ("min", "median", "max", "mean")]
    return cols


def exported_pairings(annotations, accepted=None):
    """The candidate pairings from the accepted wells; all of them where
    `accepted` is None."""
    return [p for p in candidate_pairings(annotations)
            if accepted is None or (p["plate"], p["well"]) in accepted]


def clones_by_key(annotations, accepted=None, amino_acid=False, regions=(WHOLE,)):
    """The accepted pairings grouped by clone, one per well.

    A well with two identical candidates for a chain gives two pairings of the
    same clone. It is still one well, so it is counted, listed and measured once.
    """
    groups = {}
    for pairing in exported_pairings(annotations, accepted):
        key = variant_key_of(pairing, amino_acid, regions)
        if key is None:
            continue
        wells = groups.setdefault(key, {})
        wells.setdefault((pairing["plate"], pairing["well"]), pairing)
    return {key: list(wells.values()) for key, wells in groups.items()}


def well_name(pairing, name_only=False):
    # A name-keyed set lists the record header alone; the "plate" is the file,
    # which the header already implies, so it is not repeated here.
    if name_only:
        return pairing["well"]
    return " ".join(x for x in (pairing["plate"], pairing["well"]) if x)


def accepted_wells(verdicts, export):
    """The wells whose clones leave the block, by the export setting."""
    allowed = EXPORT_VERDICTS[export]
    if allowed is None:
        return None
    return {(w["plate"], w["well"]) for w in verdicts if w["verdict"] in allowed}


def write_abundance(path, annotations, accepted=None, amino_acid=False, regions=(WHOLE,)):
    """Wells per plate, per variant: the long shape an abundance column needs.

    The sample is the plate, so a variant seen on two plates carries a count
    for each rather than one total.
    """
    groups = clones_by_key(annotations, accepted, amino_acid, regions)

    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["sampleId", "variantKey", "wellCount"])
        for members in sorted(groups.values(), key=lambda g: -len(g)):
            per_plate = {}
            for m in members:
                per_plate[m["plate"]] = per_plate.get(m["plate"], 0) + 1
            for plate in sorted(per_plate):
                writer.writerow([plate or "set", clone_key(members[0], amino_acid, regions),
                                 per_plate[plate]])


def write_trace_reads(path, annotations, sequences, reads, accepted=None, amino_acid=False,
                      regions=(WHOLE,)):
    """The one read the sequence viewer shows per variant and chain.

    A variant is the clone's first well, the same well its sequences are taken
    from in the clones table. Of the reads behind that well's sequence, the one
    with the longest usable stretch is the one worth looking at. `chain` is the
    paired-chain letter the exported columns carry: A heavy, B light.
    """
    by_id = {m["id"]: m for m in sequences}
    usable = {r["path"]: r.get("usableLength") or 0 for r in reads}
    groups = clones_by_key(annotations, accepted, amino_acid, regions)

    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["variantKey", "chain", "path"])
        for members in groups.values():
            first = members[0]
            key = clone_key(first, amino_acid, regions)
            for side, chain in (("heavy", "A"), ("light", "B")):
                entry = first.get(side)
                paths = by_id.get(entry["id"], {}).get("reads", []) if entry else []
                if paths:
                    writer.writerow([key, chain, max(paths, key=lambda p: usable.get(p, 0))])


def clone_key(pairing, amino_acid=False, regions=(WHOLE,)):
    """The key mixcr-clonotyping gives a clonotype, built the same way.

    SHA-256 of the identity parts joined by "#", in base64 with only letters
    and digits kept, cut to the 21 characters that hold 120 bits. The same
    chains get the same key in every run.
    """
    parts = variant_key_of(pairing, amino_acid, regions).split("\u0000")
    digest = hashlib.sha256("#".join(parts).encode()).digest()
    return re.sub(r"[^a-zA-Z0-9]", "", base64.b64encode(digest).decode())[:21]


def clone_labels(keys):
    """Short ids for keys, as mixcr-clonotyping writes them: "C-" and the first
    five letters of the key, uppercased. Keys that share those letters are
    numbered in key order from the second on: C-ABCDE, C-ABCDE-2."""
    by_prefix = {}
    for key in sorted(keys):
        by_prefix.setdefault(re.sub(r"\d", "", key)[:5].upper(), []).append(key)
    labels = {}
    for prefix, members in by_prefix.items():
        for rank, key in enumerate(members, start=1):
            labels[key] = "C-" + prefix if rank == 1 else "C-%s-%d" % (prefix, rank)
    return labels


def assembled(entry, alphabet, regions):
    """One chain's assembling feature: the regions it spans, joined in order. Empty
    where the chain reaches none of them."""
    bases = (entry or {}).get(alphabet) or {}
    return "".join(bases.get(region, "") for region in regions)


def variant_key_of(pairing, amino_acid=False, regions=(WHOLE,)):
    """Exact identity: both chains letter for letter, on the set's own alphabet.

    Nucleotide by default; amino acid when the set carried no nucleotide. The
    alphabet is one declared choice per run, not read off each sequence: a blind
    "nt if present, else aa" fallback would collapse a short nucleotide read on
    amino acid and change which clones appear.

    `regions` is the assembling feature: the whole domain unless the run says
    otherwise. Imputed letters are never part of it — identity is what was read.
    """
    alphabet = "aa" if amino_acid else "nt"
    key = "\u0000".join([
        assembled(pairing["heavy"], alphabet, regions),
        assembled(pairing["light"], alphabet, regions),
    ])
    return None if key == "\u0000" else key


def best_verdict(members, by_well):
    """The verdict and first reason of the best well behind a variant.

    The same sequence can read cleanly in one well and badly in another; the
    clean well is what vouches for the sequence.
    """
    order = [PASSED, WARNING, FAILED]
    found = [by_well[(m["plate"], m["well"])] for m in members
             if (m["plate"], m["well"]) in by_well]
    if not found:
        return "", ""
    best = min(found, key=lambda w: order.index(w["verdict"]))
    return best["verdict"], best["reason"]


def measured(members, prop, name_identity=False):
    """A clone's readings of one property, each with the well it was read in."""
    seen = []
    for m in members:
        v = property_value(prop["values"], m["plate"], m["well"])
        if v is not None and v != "":
            seen.append((well_name(m, name_identity), v))
    return seen


def write_clones(path, annotations, sequences, properties, counts=None, accepted=None,
                   verdicts=(), name_identity=False, amino_acid=False, parent_rows=None,
                   subregions=(), regions=(WHOLE,), extra=()):
    """One row per distinct clone, with every well it was seen in.

    Identity is both chains letter for letter, on the set's own alphabet
    (nucleotide by default, amino acid for an AA set), and nothing looser (R17).
    After collapse a clone is not in a well; it was observed in several, so the
    wells travel with it and so does everything measured on each of them (R12).

    With `parent_rows` (a list) each row also carries its lead call per chain, and
    `(key, heavy call, light call)` is appended to `parent_rows` for the state matrix.
    """
    by_id = {m["id"]: m for m in sequences}
    by_well = {(w["plate"], w["well"]): w for w in verdicts}
    groups = clones_by_key(annotations, accepted, amino_acid, regions)

    header = ["variantKey"] + clone_columns(properties, extra)
    if parent_rows is not None:
        header += parent_calls.side_columns(subregions)
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        if counts is not None:
            counts["pairsIn"] = sum(len(g) for g in groups.values())
            counts["clonesOut"] = len(groups)
        keys = {id(g): clone_key(g[0], amino_acid, regions) for g in groups.values()}
        labels = clone_labels(keys.values())
        for members in sorted(groups.values(), key=lambda g: -len(g)):
            first = members[0]
            key = keys[id(members)]
            row = [key, labels[key], ", ".join(well_name(m, name_identity) for m in members), len(members),
                   first["status"]]
            row += best_verdict(members, by_well)
            row += (side_cells(first["heavy"], by_id, extra, regions)
                    + side_cells(first["light"], by_id, extra, regions))

            for i, prop in enumerate(properties):
                # Each value keeps its well, so a well nobody measured shows by
                # its absence rather than shifting the others.
                seen = measured(members, prop, name_identity)
                values = [v for _, v in seen]
                # R15: six wells reading differently is a result in itself, and
                # one summarised number hides it. A clone whose wells agree
                # carries no mark.
                disagrees = "yes" if len(set(values)) > 1 else ""
                summary = summarise(values)
                value = primary_value(values, prop.get("type"))
                row += [value, ", ".join("%s: %s" % pair for pair in seen), disagrees]
                if prop.get("type") in ("Long", "Double"):
                    row += [summary[s] if summary else "" for s in ("min", "median", "max", "mean")]
            if parent_rows is not None:
                cells, (heavy, light) = parent_calls.clone_cells(members, subregions)
                row += cells
                parent_rows.append((key, heavy, light))
            writer.writerow(row)


def write_airr(path, annotations, sequences, properties, inputs, accepted=None,
               name_identity=False, amino_acid=False, regions=(WHOLE,)):
    """The clones table as AIRR Rearrangement rows, one per clone and chain.

    The rows follow the clones table: the same clones, in the same order, with the
    chains of the clone's first well. A row is named by the clone label and the locus,
    since the heavy and light rows of one clone share the label. `cell_id` is the
    label too: after collapse a clone is not one well, and readers that pair chains
    by cell then pair the clone's heavy and light.
    """
    by_id = {m["id"]: m for m in sequences}
    groups = clones_by_key(annotations, accepted, amino_acid, regions)
    keys = {id(g): clone_key(g[0], amino_acid, regions) for g in groups.values()}
    labels = clone_labels(keys.values())

    def rows():
        for members in sorted(groups.values(), key=lambda g: -len(g)):
            first = members[0]
            label = labels[keys[id(members)]]
            for side in ("heavy", "light"):
                entry = first.get(side)
                if not entry:
                    continue
                record = dict(entry)
                record.update(inputs.get(sequence_key(entry), {}))
                if amino_acid:
                    record.update(nucleotide="", strand="", read="", alignments={})
                locus = detected_chain(entry)
                record.update(
                    id="%s|%s" % (label, locus if locus in airr.LOCI else side),
                    locus=locus,
                    lightSide=side == "light",
                    cellId=label,
                    wells=", ".join(well_name(m, name_identity) for m in members),
                    wellCount=len(members),
                    meanQuality=by_id.get(entry["id"], {}).get("meanQuality", ""),
                )
                row = airr.row(record)
                row["properties"] = [
                    primary_value([v for _, v in measured(members, p, name_identity)],
                                  p.get("type"))
                    for p in properties]
                yield row

    return airr.write(path, rows(), [p["name"] for p in properties])


def chain_reasons(entry):
    """What is wrong with one chain the sequence identified, as failed and warning reasons."""
    failed, warning = set(), set()
    if "callReasons" in entry:
        # A many-reads side carries the calling stage's reasons, the same ones the side
        # panel shows (a side that can't be called gets its own entry's reason).
        failed |= set(entry["callReasons"])
    elif entry.get("status") not in (STATUS_ANNOTATED, parent_calls.FROM_REFERENCE):
        failed.add("Annotation failed")
    elif not entry.get("domainComplete"):
        failed.add("Incomplete domain")
    elif entry.get("stopRegion"):
        failed.add("Non productive")
    if entry.get("pairStatus") == UNPAIRED:
        failed.add("Missing chain")
    if entry.get("pairStatus") == AMBIGUOUS:
        warning.add("Ambiguous pairing")
    if ((entry.get("mixedPositions") or 0) > MIXED_LIMIT
            or (entry.get("mixedPositionsDomain") or 0) > DOMAIN_MIXED_LIMIT):
        warning.add("Mixed sequence")
    if entry.get("chainMismatch"):
        warning.add(CHAIN_SWAPPED if entry.get("consensusList") is not None
                    else "Chain label disagrees")
    if entry.get("otherChain"):
        warning.add(OTHER_CHAIN)
    if entry.get("namedMinority"):
        warning.add(NAMED_MINORITY)
    return failed, warning


def well_verdicts(annotations, sequences):
    """One verdict per well, from its worst chain.

    A file whose read died is a failed attempt, not a failed well. A chain that
    read but numbered nothing means the well failed to describe it, unless the
    same side is already held by a complete chain: a dual-primer protocol fires
    both light primers at every well, so the empty light beside a clean pair is
    another failed attempt. A well with no germline passes: lacking a reference
    is not a failed annotation (R31).
    """
    by_id = {m["id"]: m for m in sequences}
    groups = {}
    for entry in annotations:
        groups.setdefault((entry["plate"], entry["well"]), []).append(entry)

    out = []
    for (plate, well), members in sorted(groups.items()):
        # A stray of a rare side doesn't count for the well (see mark_stray_sides).
        members = [e for e in members if not e.get("straySide")]
        described = [e for e in members if e.get("observedChain")]
        read = [e for e in members if by_id.get(e["id"], {}).get("source") != "none"]
        failed, warning = set(), set()
        if not read:
            # A many-reads pool with no consensus says so; any other well read nothing usable.
            failed |= ({r for e in members for r in e.get("callReasons") or ()}
                       or {"Low read quality"})
        else:
            for entry in read:
                if entry.get("observedChain"):
                    continue
                side = SIDES.get(DECLARED_CLASS.get(entry["declaredChain"].strip().lower(), ""), "")
                if not (side and chain_passed(members, side)):
                    failed.add("Annotation failed")
                    break
        for entry in described:
            f, c = chain_reasons(entry)
            failed |= f
            warning |= c

        failed_reasons = [r for r in FAILED_REASONS if r in failed]
        warning_reasons = [r for r in WARNING_REASONS if r in warning]
        reasons = failed_reasons + warning_reasons
        verdict = FAILED if failed else WARNING if warning else PASSED
        out.append({
            "plate": plate,
            "well": well,
            "verdict": verdict,
            "reason": reasons[0] if reasons else PASSED,
            "reasons": reasons,
            "failedReasons": failed_reasons,
            "warningReasons": warning_reasons,
        })
    return out


def main_problem(wells):
    """The most common reason among the failed wells, or among those needing a
    look where nothing failed, with its count."""
    for verdict, order in ((FAILED, FAILED_REASONS), (WARNING, WARNING_REASONS)):
        counts = {}
        for w in wells:
            if w["verdict"] == verdict:
                counts[w["reason"]] = counts.get(w["reason"], 0) + 1
        if counts:
            top = max(order, key=lambda r: (counts.get(r, 0), -order.index(r)))
            return "%s (%d)" % (top, counts[top])
    return ""


def share(part, whole):
    return round(part / whole, 4) if whole else 0.0


def chain_passed(members, side):
    """Whether the well holds a chain of this side with nothing wrong with it."""
    for entry in members:
        if SIDES.get(entry.get("observedChain", "")) == side:
            failed, warning = chain_reasons(entry)
            if not failed and not warning:
                return True
    return False


def qc_row(wells, keys_by_well, chains_by_well, sequences, reads):
    """One plate's numbers, or the whole set's.

    `keys_by_well` holds the antibodies of the wells that did not fail, and
    `chains_by_well` every well's annotated chains. A well is redundant when an
    antibody of it is also in another well among `keys_by_well`.
    """
    n = len(wells)
    passed = sum(1 for w in wells if w["verdict"] == PASSED)
    seen = {}
    for keys in keys_by_well.values():
        for key in keys:
            seen[key] = seen.get(key, 0) + 1
    with_antibody = [keys for keys in keys_by_well.values() if keys]
    redundant = sum(1 for keys in with_antibody if any(seen[k] > 1 for k in keys))
    produced = [m for m in sequences if m.get("source") not in (None, "none")]
    return {
        "wells": n,
        "passed": passed,
        "passedShare": share(passed, n),
        "heavyPassed": sum(1 for m in chains_by_well.values() if chain_passed(m, "heavy")),
        "lightPassed": sum(1 for m in chains_by_well.values() if chain_passed(m, "light")),
        "warning": sum(1 for w in wells if w["verdict"] == WARNING),
        "failed": sum(1 for w in wells if w["verdict"] == FAILED),
        "usableReadsShare": share(sum(1 for r in reads if r.get("kept")), len(reads)),
        "mergedShare": share(sum(1 for m in produced if m.get("source") == "merged"), len(produced)),
        # Many-reads forms: reads that went into a consensus, out of all reads, and the
        # wells where a chain side lists more than one consensus.
        "keptReadsShare": share(sum(r.get("counted", 0) for r in reads),
                                sum(r.get("reads", 0) for r in reads if "counted" in r)),
        "multiConsensusWells": len({(m.get("plate"), m.get("well")) for m in produced
                                    if (m.get("consensuses") or 0) > 1}),
        "mainProblem": main_problem(wells),
        "uniqueAntibodies": len(seen),
        "redundantShare": share(redundant, len(with_antibody)),
    }


def plate_summary(verdicts, annotations, sequences=(), reads=(), amino_acid=False,
                  regions=(WHOLE,)):
    """One row per plate, and the same numbers for the whole set.

    Unique antibodies count only wells that gave a usable one. A variant found on
    two plates counts on each, so the plate rows do not add up to the total.
    Redundancy is counted the same way: within the plate for its row, across
    the set for the total. `reads` is every file, with `kept` set on those that
    survived trimming.
    """
    usable = {(w["plate"], w["well"]) for w in verdicts if w["verdict"] != FAILED}
    keys = {}
    for pairing in candidate_pairings(annotations):
        key = variant_key_of(pairing, amino_acid, regions)
        where = (pairing["plate"], pairing["well"])
        if key is not None and where in usable:
            keys.setdefault(where, set()).add(key)
    chains = {}
    for entry in annotations:
        chains.setdefault((entry["plate"], entry["well"]), []).append(entry)

    def row(plate=None):
        # File rows name a set without plates "No plate"; verdicts leave it empty.
        mine = ((lambda p: True) if plate is None
                else (lambda p: (p if p != NO_PLATE else "") == plate))
        return qc_row([w for w in verdicts if mine(w["plate"])],
                      {k: v for k, v in keys.items() if mine(k[0])},
                      {k: v for k, v in chains.items() if mine(k[0])},
                      [m for m in sequences if mine(m.get("plate", ""))],
                      [r for r in reads if mine(r.get("plate", ""))])

    plates = [dict(plate=plate or NO_PLATE, **row(plate))
              for plate in sorted({w["plate"] for w in verdicts})]
    return plates, dict(plates=len(plates), **row())


PLATE_COLUMNS = ["plate", "wells", "passed", "passedShare", "heavyPassed", "lightPassed",
                 "warning", "failed", "usableReadsShare", "mergedShare",
                 "keptReadsShare", "multiConsensusWells",
                 "totalReads", "meanReadQuality", "medianReadLength", "mainProblem",
                 "uniqueAntibodies", "redundantShare"]


def write_plates(path, plates):
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(PLATE_COLUMNS)
        for row in plates:
            # Read statistics come only from a many-reads reader (nanopore).
            writer.writerow([blank_none(row.get(c)) for c in PLATE_COLUMNS])


# A plate is drawn at its real size even where only a corner of it was used, so
# a half-filled plate reads as half-filled rather than as a small full one.
STANDARD_LAYOUTS = [(8, 12), (16, 24)]
NO_FILE = "No file"
WELL_SIDE_FIELDS = ["meanQuality", "length", "mixedPositions"]
# Per side, from the sequence, for many-reads forms (nanopore); empty for the others.
WELL_SIDE_MANY_READS = ["callShare", "consensuses", "usedMeanQuality"]
# A many-reads well's reads, all its files together: quality and median length.
WELL_MANY_READS = ["meanReadQuality", "medianReadLength"]


def parse_well(well):
    """A well's row letter and column number, or None for a name off the grid."""
    m = re.match(r"^([A-Za-z]{1,2})0*([0-9]{1,2})$", well.strip())
    if not m or int(m.group(2)) < 1:
        return None
    return m.group(1).upper(), int(m.group(2))


def row_index(row):
    n = 0
    for ch in row:
        n = n * 26 + ord(ch) - 64
    return n - 1


def row_label(index):
    n, out = index + 1, ""
    while n > 0:
        out = chr(65 + (n - 1) % 26) + out
        n = (n - 1) // 26
    return out


def well_columns(properties):
    cols = ["plate", "row", "column", "verdict", "reason"]
    cols += ["%s_%s" % (side, f) for side in ("heavy", "light")
             for f in WELL_SIDE_FIELDS + WELL_SIDE_MANY_READS]
    return cols + WELL_MANY_READS + ["prop_%d" % i for i in range(len(properties))]


def write_wells(path, verdicts, annotations, sequences, properties, well_stats=None):
    """One row per well of every plate, the plate map's data.

    Every well of the plate's layout gets a row, so a dead row or edge shows as
    a gap rather than as a smaller plate. A well with no file reads "No file".
    Each chain's values sit in its own column, by the side the sequence itself
    shows. A well named off the grid has no place to go and is left out.
    `well_stats` (many-reads sets) holds each well's read quality and length, by
    plate and well.
    """
    well_stats = well_stats or {}
    by_id = {m["id"]: m for m in sequences}
    by_well = {(w["plate"], w["well"]): w for w in verdicts}
    sides = {}
    for entry in annotations:
        side = SIDES.get(entry.get("observedChain", ""))
        if side and counts_as_chain(entry):
            sides.setdefault((entry["plate"], entry["well"], side), entry)

    placed = {}
    for (plate, well), w in by_well.items():
        position = parse_well(well)
        if position:
            placed[(plate, position)] = (well, w)

    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(well_columns(properties))
        for plate in sorted({plate for plate, _ in placed}):
            positions = [pos for p, pos in placed if p == plate]
            rows = max(row_index(r) + 1 for r, _ in positions)
            columns = max(c for _, c in positions)
            rows, columns = next(((r, c) for r, c in STANDARD_LAYOUTS
                                  if rows <= r and columns <= c), (rows, columns))
            for r in range(rows):
                for c in range(1, columns + 1):
                    row = row_label(r)
                    well, w = placed.get((plate, (row, c)), (None, None))
                    cells = [plate or NO_PLATE, row, c,
                             w["verdict"] if w else NO_FILE, w["reason"] if w else NO_FILE]
                    for side in ("heavy", "light"):
                        entry = sides.get((plate, well, side)) if well else None
                        sequence = by_id.get(entry["id"], {}) if entry else {}
                        cells += [sequence.get("meanQuality", ""), sequence.get("length", ""),
                                  (entry or {}).get("mixedPositions", "")]
                        cells += [blank_none(sequence.get(f)) for f in WELL_SIDE_MANY_READS]
                    stats = well_stats.get(plate, {}).get(well, {}) if well else {}
                    cells += [blank_none(stats.get(f)) for f in WELL_MANY_READS]
                    cells += [(property_value(p["values"], plate, well or "") or "") if well else ""
                              for p in properties]
                    writer.writerow(cells)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True, help="The trace report, for the sequence list")
    p.add_argument("--sequences", required=False, help="Sequence nucleotide FASTA")
    p.add_argument("--scheme", required=True, choices=SCHEMES)
    p.add_argument("--assemble-feature", default=WHOLE,
                   help="The feature two wells must share to be one clone")
    p.add_argument("--assemble-regions", default=",".join(REGIONS),
                   help="The regions that feature spans, in order, comma separated")
    p.add_argument("--impute-regions", default="",
                   help="The regions outside that feature, completed from germline or "
                        "reference; empty switches imputation off")
    p.add_argument("--mixcr", required=False, help="MiXCR exportAlignments TSV")
    p.add_argument("--mixcr-imputed", required=False,
                   help="MiXCR exportAlignments TSV from the rigid-boundary pass, holding "
                        "the domain with germline letters where the read fell short")
    p.add_argument("--constant", required=False,
                   help="MiXCR exportAlignments TSV from the C-boundary pass, for the C gene "
                        "and isotype the domain-trimmed main align cannot see")
    p.add_argument("--out", required=True)
    p.add_argument("--out_summary", required=False,
                   help="The report without the per-sequence annotations, small enough "
                        "for the block to keep as an inline value")
    p.add_argument("--out_consensuses", required=False,
                   help="A many-reads set's consensuses per sequence, as JSON, for the side panel")
    p.add_argument("--out_sequences_tsv", required=False, help="One row per sequence, for the p-frame")
    p.add_argument("--out_pairs_tsv", required=False,
                   help="One row per pair, the two chains side by side")
    p.add_argument("--out_clones_tsv", required=False,
                   help="One row per distinct clone, with the wells behind it")
    p.add_argument("--out_abundance_tsv", required=False,
                   help="Wells per plate, per variant")
    p.add_argument("--out_trace_reads_tsv", required=False,
                   help="The read the sequence viewer shows, per variant and chain")
    p.add_argument("--out_wells_tsv", required=False,
                   help="One row per well of every plate, for the plate map")
    p.add_argument("--out_plates_tsv", required=False,
                   help="One row per plate: how its wells came out")
    p.add_argument("--out_airr_tsv", required=False,
                   help="The exported sequences as an AIRR Rearrangement TSV")
    p.add_argument("--out_sides", required=False,
                   help="The clone sides the set has sequences for, as a JSON list")
    p.add_argument("--out_pairing", required=False,
                   help="The run's pairing mode, as a JSON string: construct for scFv reads, "
                        "else declared")
    p.add_argument("--peaks", required=False,
                   help="Each kept read's bases and mixed positions, as JSON")
    p.add_argument("--export", choices=sorted(EXPORT_VERDICTS), default="passed",
                   help="Which well verdicts reach the variants and abundance tables")
    p.add_argument("--properties", required=False, help="Mapped sheet columns, as JSON")
    p.add_argument("--pair-by-side", action="store_true",
                   help="A many-reads set whose file names give no chain: pair a well's "
                        "heavy and light sequences when the set holds both sides")
    p.add_argument("--pair-min-well-share", type=float, default=0.1,
                   help="With --pair-by-side: the share of the set's wells each side must "
                        "show in for pairing to apply")
    p.add_argument("--chains-declared", action="store_true",
                   help="The set states which chain each file holds, so pairing applies")
    p.add_argument("--name-identity", action="store_true",
                   help="Clones are keyed by a header name, not a well, so the clone table "
                        "lists the header alone rather than the file-and-well")
    p.add_argument("--amino-acid", action="store_true",
                   help="The set is amino acid: no nucleotide and no germline, and clones "
                        "collapse on the amino-acid VDJRegion, not the nucleotide one")
    p.add_argument("--multi-consensus", action="store_true",
                   help="A many-reads set: each sequence lists candidate consensuses, and the "
                        "calling stage picks one per side")
    p.add_argument("--min-call-share", type=float, default=0.5,
                   help="The least share of its side's reads the call must hold")
    p.add_argument("--max-second-ratio", type=float, default=0.5,
                   help="A second productive entry with this share of the call's reads or "
                        "more means two clones, and no call")
    p.add_argument("--min-call-reads", type=int, default=3,
                   help="The fewest reads a call may rest on; 0 for no minimum")
    p.add_argument("--other-chain-share", type=float, default=0.1,
                   help="With chains in the file names: a consensus of the other chain with this "
                        "share of the called chain's reads, not the well's other call, warns")
    p.add_argument("--consensus-min-reads", type=int, default=3,
                   help="The fewest reads any consensus has; a call minimum at or under it "
                        "can't fail a call")
    p.add_argument("--frame-cdr3-shift", type=int, default=3,
                   help="MiXCR's frame flags count only when its CDR3 is within this many nt "
                        "of the main pass's")
    p.add_argument("--frame-j-gap", type=int, default=100,
                   help="MiXCR's frame flags count only when its J starts at most this many nt "
                        "after its V")
    p.add_argument("--parent_assignments", required=False,
                   help="mitool --read-assignments TSV; with it each clone gets its lead call")
    p.add_argument("--parent_read_ids", required=False,
                   help="The read id at each mitool read index, one per line")
    p.add_argument("--parent_variants", required=False, help="mitool variants TSV")
    p.add_argument("--parent_aa_variants", required=False, help="mitool aa-variants TSV")
    p.add_argument("--parent_state_matrix", required=False, help="mitool aa-state-matrix TSV")
    p.add_argument("--parent_leads", required=False,
                   help="The references, as the JSON prepare was given")
    p.add_argument("--parent_subregions", required=False,
                   help="The references' named sub-regions, as JSON [{side, name}]")
    p.add_argument("--out_parent_state_tsv", required=False,
                   help="The aa state matrix keyed by clone")
    for bucket in BUCKETS:
        p.add_argument("--csv_%s" % bucket.lower(), required=False)
    args = p.parse_args(argv)

    # What makes two wells one clone, and what imputation completes. The workflow reads
    # the feature and hands the lists over, so the rule lives in one place.
    assemble_regions = [r for r in args.assemble_regions.split(",") if r]
    impute_regions = [r for r in args.impute_regions.split(",") if r]
    imputing = bool(impute_regions)
    # A feature that spans several regions has no column of its own; one that is a
    # single region already has one.
    extra = ([SPAN] if len(assemble_regions) > 1 and args.assemble_feature != WHOLE else [])
    extra += [IMPUTED] if imputing else []

    trace_report = json.loads(pathlib.Path(args.report).read_text())
    sequences = trace_report["sequences"]
    by_bucket = {b: read_anarci(getattr(args, "csv_%s" % b.lower())) for b in BUCKETS}
    aligned = read_mixcr(args.mixcr, args.multi_consensus)
    constant = read_constant(args.constant)
    frame_flags = (read_constant(args.constant, _FRAME_FIELDS, keep_empty=True)
                   if args.multi_consensus else {})
    settings = CallSettings(args.min_call_share, args.max_second_ratio, args.min_call_reads,
                            args.frame_cdr3_shift, args.frame_j_gap, args.consensus_min_reads,
                            args.other_chain_share)
    nucleotides = read_fasta(args.sequences)
    peaks = json.loads(pathlib.Path(args.peaks).read_text()) if args.peaks else {}

    annotations, not_numbered, not_aligned = [], [], []
    # What the AIRR export needs beyond the entry, by sequence key: the consensus, the
    # strand it was numbered on, the junction, and MiXCR's read and alignments. Kept out
    # of the entry because only the AIRR file uses them.
    airr_inputs = {}

    def remember(entry, nucleotide, mixcr_id):
        hit = aligned.get(mixcr_id) or {}
        frame = entry.get("frame")
        reverse = bool(nucleotide) and frame is not None and frame >= 3
        airr_inputs[sequence_key(entry)] = {
            "nucleotide": nucleotide or "",
            "strand": reverse_complement(nucleotide) if reverse else (nucleotide or ""),
            "revComp": reverse,
            "junctionAa": entry.pop("junctionAa", ""),
            "junctionNt": entry.pop("junctionNt", ""),
            "read": (hit.get("readSequence", "") or "").split(",")[0],
            "alignments": {
                gene: (parse_alignment(value), alignment_germline_size(value))
                for gene, value in (
                    (g, (hit.get("%sAlignment" % g.lower(), "") or "").split(",")[0])
                    for g in ("V", "D", "J"))
            },
        }
    def fill_domain(entry, pick, nucleotide, sequence):
        """One variable domain's regions, translation and QC, onto `entry`."""
        bucket, frame, (labels, residues, _s, start, chain_type), _sc = pick
        entry["frame"] = frame
        entry["observedChain"] = bucket
        # ANARCI's own kappa/lambda call for the winning domain.
        entry["anarciChainType"] = chain_type
        amino, bases = build_regions(
            labels,
            residues,
            REGION_RANGES[args.scheme][BUCKET_TABLE[bucket]],
            codon_reader(nucleotide, frame) if nucleotide else None,
            start,
        )
        entry["aa"] = amino
        if args.scheme in CONSERVED:
            junction_aa, junction_nt = junction(
                labels,
                residues,
                CONSERVED[args.scheme][BUCKET_TABLE[bucket]],
                codon_reader(nucleotide, frame) if nucleotide else None,
                start,
            )
            if junction_aa:
                entry["junctionAa"] = junction_aa
            if junction_nt:
                entry["junctionNt"] = junction_nt
        if nucleotide:
            entry["nt"] = bases
            # How much read sits outside the domain at each end (5' and 3'), for
            # traceability. Flanks larger than a V-plus-constant read explains get an
            # informational note; not for a many-reads consensus, which runs from the
            # leader into the constant region.
            flanks = read_flanks(nucleotide, frame, bases.get("VDJRegion", ""))
            if flanks:
                entry["flank5Nt"], entry["flank3Nt"] = flanks
                if not args.multi_consensus and flanks[0] + flanks[1] > FLANK_UNUSUAL_NT:
                    entry["unusualFlank"] = "yes"
        # CDR3 length from the regions the block itself built, so it matches
        # the block's own CDR3 columns. nt in nucleotides, aa in residues.
        if amino.get("CDR3"):
            entry["cdr3LenAa"] = len(amino["CDR3"])
        if nucleotide and bases.get("CDR3"):
            entry["cdr3LenNt"] = len(bases["CDR3"])
        entry["status"] = STATUS_ANNOTATED if any(amino.values()) else STATUS_FAILED
        if entry["status"] == STATUS_ANNOTATED:
            entry["domainComplete"] = domain_complete(entry)
            entry["stopRegion"] = stop_region(entry)
            entry["regionStatus"] = region_status(entry)
            # Unknown, not unproductive, where the read stopped short.
            entry["productive"] = (
                "" if not entry["domainComplete"] and not entry["stopRegion"]
                else "no" if entry["stopRegion"] else "yes"
            )
            # mixcr-clonotyping names this true/false; the sequence table keeps
            # the block's own yes/no for reading.
            entry["productiveFlag"] = {"yes": "true", "no": "false"}.get(
                entry["productive"], "")
            reads = [peaks[p] for p in sequence.get("reads", []) if p in peaks]
            mixed = mixed_positions(bases.get("CDR3", "") if nucleotide else "", reads)
            if mixed is not None:
                entry["mixedPositions"] = mixed
            mixed_all = mixed_positions(bases.get("VDJRegion", "") if nucleotide else "", reads)
            if mixed_all is not None:
                entry["mixedPositionsDomain"] = mixed_all

    def join_mixcr(entry, chosen, where, source, constant_hit=None):
        """One domain's germline track, from the MiXCR alignment filed under `chosen`.
        The constant call is filed under `chosen` too, unless `constant_hit` is given."""
        hit = aligned.get(chosen)
        if hit is not None:
            # MiXCR writes "-" where it found no hit. An absent gene is absent,
            # not a gene called "-". The same copy carries the germline gene
            # calls, the isotype and the somatic-hypermutation counts and rates.
            for field in ("vGene", "dGene", "jGene", "cGene", "vHit", "dHit",
                          "jHit", "cHit", "isotype", "vAlignment",
                          "vNtMutCount", "vNtMutRate", "vAaMutCount", "vAaMutRate",
                          "jNtMutCount", "jNtMutRate", "jAaMutCount", "jAaMutRate",
                          "nMutations", "nAaMutCDR", "nAaMutFWR",
                          "vjJunctionLen", "vdJunctionLen", "djJunctionLen"):
                value = hit.get(field, "")
                if value not in ("", "-"):
                    entry[field] = value
            # The C gene, C hit and isotype come from the constant-boundary pass. The
            # domain-trimmed main align has no constant region, so its copies above are
            # empty; this fills them where the read's tail is a real constant.
            for field, value in (constant.get(chosen, {}) if constant_hit is None
                                 else constant_hit).items():
                entry[field] = value
            # `chains` is MiXCR's locus; it travels under its own entry name.
            if hit.get("chains", "") not in ("", "-"):
                entry["mixcrChains"] = hit["chains"]
            # The share of amino-acid changes that fall in the CDRs. Honest only
            # when some mutation was seen; left empty when V reads as germline.
            cdr = _to_number(entry.get("nAaMutCDR"))
            fwr = _to_number(entry.get("nAaMutFWR"))
            if cdr is not None and fwr is not None and cdr + fwr > 0:
                entry["fractionCDRMutations"] = round(cdr / (cdr + fwr), 4)
            # Total added nucleotides: VD + DJ junctions for a chain with a D gene,
            # else the VJ junction. Matches mixcr-clonotyping.
            vd = _to_number(entry.get("vdJunctionLen"))
            dj = _to_number(entry.get("djJunctionLen"))
            vj = _to_number(entry.get("vjJunctionLen"))
            if vd is not None and dj is not None:
                entry["totalAddedNt"] = int(vd + dj)
            elif vj is not None:
                entry["totalAddedNt"] = int(vj)
            own_vdj = (entry.get("nt") or {}).get("VDJRegion", "")
            read = (hit.get("readSequence", "") or "").split(",")[0]
            genes = [("V", hit.get("vAlignment", "")),
                     ("D", hit.get("dAlignment", "")),
                     ("J", hit.get("jAlignment", ""))]
            # V/D/J/C coverage for the viewer, re-based onto the block's own VDJRegion.
            # MiXCR's own segment markup first; when it is absent (the CDR3 window was not
            # covered though V still aligned) the segments are derived from the same
            # alignments, so a V-only read still shows its V segment and gene, not a blank.
            segments = project_segments(hit.get("mixcrSegmentsNt", ""),
                                        hit.get("mixcrVdjNt", ""), own_vdj)
            if not segments:
                segments = segments_from_alignments(read, genes, own_vdj)
            if segments:
                entry["segmentsNt"] = segments
            # The germline for the viewer's mismatch track, rebuilt from the V/D/J
            # alignments and projected onto the block's VDJRegion. The sample base
            # shows a match, the germline base a difference, a gap where no gene is
            # templated (the junction, the flanks).
            over_read = reconstruct_germline_over_read(read, [a for _, a in genes])
            germline = project_germline(read, over_read, own_vdj)
            if germline:
                entry["germlineNt"] = germline
                entry["germlineAa"] = translate_germline(germline)
        elif args.mixcr and source != "none":
            # R31: no germline is not a failed annotation. The sequence keeps its
            # regions, its chain and its translation.
            not_aligned.append(where.strip())

    def base_entry(sequence, read_id):
        return {
            "id": sequence["id"],
            # The record the bases came from; differs from `id` where a single read
            # numbered better than the merge.
            "readId": read_id,
            "plate": sequence["plate"],
            "well": sequence["well"],
            "declaredChain": sequence["chain"],
            "pairKey": sequence.get("pairKey", ""),
            # A many-reads well with no chain in its file names holds a heavy and a
            # light sequence; the side keeps their sequence keys apart.
            **({"sideTag": sequence["sideTag"]} if sequence.get("sideTag") else {}),
        }

    def annotate_candidate(sequence, candidate):
        """One candidate consensus of a many-reads side, annotated as a sequence of its
        own, with whether it is productive: complete, no stop codon, and in frame by
        MiXCR on the full consensus where MiXCR read the block's domain."""
        cid = candidate["id"]
        annotated = base_entry(sequence, cid)
        nucleotide = nucleotides.get(cid)
        picks = scfv_split(cid, by_bucket, args.scheme)
        pick = next((p for p in picks if SIDES.get(p[0]) == candidate.get("side")),
                    picks[0] if picks else None)
        if pick:
            fill_domain(annotated, pick, nucleotide, sequence)
        else:
            annotated["status"] = STATUS_FAILED
        # Germline and genes only; a missing alignment is noted once, for the side.
        join_mixcr(annotated, cid, "", "none")

        full = frame_flags.get(cid)
        state = frame_state(full)
        offset = cut_offset(pick)
        counts = (full is not None and state != "unknown"
                  and frame_flag_counts(full, aligned.get(cid), offset, settings))
        bad = counts and state in ("oof", "stop")
        whole = (annotated.get("status") == STATUS_ANNOTATED and annotated.get("domainComplete")
                 and not annotated.get("stopRegion"))
        failure = (FRAMESHIFT if bad and state == "oof"
                   else STOP_CODON if bad or annotated.get("stopRegion") else None)
        productive = bool(whole and not bad)
        annotated["frameshift"] = "yes" if counts and state == "oof" else "no" if counts else ""
        annotated["productive"] = ("no" if failure else "yes" if productive
                                   else annotated.get("productive", ""))
        annotated["productiveFlag"] = {"yes": "true", "no": "false"}.get(annotated["productive"], "")
        return {"id": cid, "reads": candidate["readSupport"], "side": candidate.get("side"),
                "locus": candidate.get("locus"), "length": candidate.get("length"),
                "meanQuality": candidate.get("meanQuality"), "entry": annotated,
                "key": merge_key(annotated, cid), "productive": productive,
                "frameshift": annotated["frameshift"], "failure": failure}

    def call_side(sequence, where):
        """The calling stage for one many-reads side: every candidate annotated, merged
        by V, J and CDR3, and the side's call chosen. Returns the side's entry, which
        carries the call (or, when the side fails, the entry it shows) and every merged
        entry for the side panel. Every value shown is after the merge."""
        candidates = sequence.get("candidates") or []
        if not candidates:
            entry = base_entry(sequence, sequence["id"])
            entry["status"] = STATUS_FAILED
            entry["callReasons"] = [NO_CONSENSUS]
            sequence["consensuses"] = 0
            return entry
        entries = merge_candidates([annotate_candidate(sequence, c) for c in candidates])
        side = sequence.get("side")
        side_reads = sequence.get("sideReads") or {}
        shown, reasons = call_entry(entries, side, side_reads.get(side, 0), settings)
        if sequence.get("namedAbsent"):
            reasons = [NAMED_ABSENT]
        member = shown["shown"]
        entry = dict(member["entry"], id=sequence["id"], callReasons=reasons,
                     consensusList=consensus_rows(entries, shown, side_reads))
        remember(entry, nucleotides.get(member["id"]), member["id"])
        if sequence.get("namedMinority"):
            entry["namedMinority"] = True
        # The side the file name gives, so the side panel can mark it.
        named = SIDES.get(DECLARED_CLASS.get(sequence["chain"].strip().lower(), ""))
        if named:
            entry["namedSide"] = named
        total = side_reads.get(side, 0)
        sequence.update(length=member["length"], meanQuality=member["meanQuality"],
                        readSupport=shown["reads"],
                        callShare=round(shown["reads"] / total, 3) if total else None,
                        consensuses=sum(1 for e in entries if e["side"] == side))
        if not entry.get("observedChain"):
            not_numbered.append(where.strip())
        elif args.mixcr and member["id"] not in aligned:
            not_aligned.append(where.strip())
        return entry

    for sequence in sequences:
        where = "%s %s %s" % (sequence["plate"], sequence["well"], sequence["chain"])
        if args.multi_consensus:
            annotations.append(call_side(sequence, where))
            continue
        chosen = choose_candidate(sequence, by_bucket, args.scheme)
        nucleotide = nucleotides.get(chosen)
        picks = scfv_split(chosen, by_bucket, args.scheme)

        if len(picks) == 2:
            # An scFv read: one entry per domain, a known construct pair. The two
            # chains share the read, so they share its id and pair key; the side
            # keeps their sequence keys apart.
            for pick in picks:
                entry = base_entry(sequence, chosen)
                entry["sideTag"] = pick[0]
                entry["construct"] = True
                fill_domain(entry, pick, nucleotide, sequence)
                # trim wrote each domain as its own record, so MiXCR aligned it
                # under the read id plus the side. The constant align ran on the
                # whole read, so its call is under the read id and belongs only to
                # the domain whose locus the C gene shares.
                whole = constant.get(chosen, {})
                own = whole if constant_side(whole) == SIDES.get(pick[0]) else {}
                join_mixcr(entry, chosen + SCFV_ID_SEP + pick[0], where,
                           sequence.get("source"), constant_hit=own)
                remember(entry, nucleotide, chosen + SCFV_ID_SEP + pick[0])
                annotations.append(entry)
        else:
            entry = base_entry(sequence, chosen)
            if picks:
                fill_domain(entry, picks[0], nucleotide, sequence)
            else:
                entry["status"] = STATUS_FAILED
                # Only a sequence that produced bases can fail to be numbered. One
                # that never had a read is already accounted for upstream.
                if sequence.get("source") != "none":
                    not_numbered.append(where.strip())
            join_mixcr(entry, chosen, where, sequence.get("source"))
            remember(entry, nucleotide, chosen)
            annotations.append(entry)

    # Before pairing, so a chain whose domain a reference gave pairs like any other.
    with_parent = bool(args.parent_assignments)
    if with_parent:
        calls = parent_calls.read_calls(args.parent_assignments, args.parent_read_ids,
                                        args.parent_variants, args.parent_aa_variants)
        parent_nt = parent_calls.parent_sequences(
            json.loads(pathlib.Path(args.parent_leads).read_text())) if args.parent_leads else {}
        by_sequence = {m["id"]: m for m in sequences}
        for entry in annotations:
            entry["parent"] = calls.get(entry["readId"])
            # A many-reads side is already called on ANARCI's domain, so it keeps it.
            if not args.multi_consensus and parent_calls.fill_from_reference(
                    entry, FEATURES, WHOLE, STATUS_ANNOTATED):
                placed = ("%s %s %s" % (entry["plate"], entry["well"], entry["declaredChain"])).strip()
                if placed in not_numbered:
                    not_numbered.remove(placed)
                recount_mixed(entry, by_sequence.get(entry["id"], {}), peaks)
            reference = parent_nt.get((entry.get("parent") or {}).get("parentId", ""))
            own_vdj = (entry.get("nt") or {}).get(WHOLE, "")
            track = project_reference(reference, own_vdj) if reference and own_vdj else ""
            if track:
                # Its own field, never germlineNt/germlineAa: AIRR builds
                # germline_alignment from MiXCR's gene alignments, so writing the
                # reference into the germline would leave its two germline fields
                # describing different sequences. The clone columns pick this up
                # for the viewer's one mismatch track per chain.
                entry["referenceNt"] = track
                entry["referenceAa"] = translate_germline(track)

    if imputing:
        # Only the ends outside the assembling feature are completed. FR1 in the list
        # means the feature starts after it, FR4 that it ends before it.
        impute_domains(annotations, read_imputed(args.mixcr_imputed),
                       "FR1" in impute_regions, "FR4" in impute_regions)

    if args.multi_consensus:
        if args.chains_declared:
            mark_other_chain(annotations, sequences, settings.other_chain_share)
        mark_other_wells(annotations)
    unpaired, mismatched = pair_up(annotations, args.chains_declared, args.pair_by_side,
                                   args.pair_min_well_share)
    if args.pair_by_side and not pairing_applies(annotations, False, True,
                                                 args.pair_min_well_share):
        mark_stray_sides(annotations, args.pair_min_well_share)

    properties = (
        json.loads(pathlib.Path(args.properties).read_text()) if args.properties else []
    )
    verdicts = well_verdicts(annotations, sequences)
    if args.out_sequences_tsv:
        write_sequences(args.out_sequences_tsv, annotations, sequences, properties,
                        extra, assemble_regions)
    if args.out_pairs_tsv:
        write_pairs(args.out_pairs_tsv, annotations, sequences, verdicts, extra,
                    assemble_regions)
    accepted = accepted_wells(verdicts, args.export)
    collapse = {}
    parent_rows = [] if with_parent else None
    if args.out_clones_tsv:
        write_clones(args.out_clones_tsv, annotations, sequences, properties, collapse,
                       accepted, verdicts, name_identity=args.name_identity,
                       amino_acid=args.amino_acid, parent_rows=parent_rows,
                       subregions=(json.loads(pathlib.Path(args.parent_subregions).read_text())
                                   if args.parent_subregions else ()),
                       regions=assemble_regions, extra=extra)
    if with_parent and args.out_parent_state_tsv:
        parent_calls.write_state_matrix(args.out_parent_state_tsv, parent_rows,
                                        args.parent_state_matrix)
    if args.out_airr_tsv:
        write_airr(args.out_airr_tsv, annotations, sequences, properties, airr_inputs,
                   accepted, name_identity=args.name_identity, amino_acid=args.amino_acid,
                   regions=assemble_regions)
    if args.out_abundance_tsv:
        write_abundance(args.out_abundance_tsv, annotations, accepted, args.amino_acid,
                        assemble_regions)
    if args.out_trace_reads_tsv:
        write_trace_reads(args.out_trace_reads_tsv, annotations, sequences,
                          trace_report.get("reads", []), accepted, args.amino_acid,
                          assemble_regions)
    # A file Tracy could not read is set aside without ever becoming a read.
    called = {r["path"] for r in trace_report.get("reads", [])}
    files = trace_report.get("reads", []) + [
        dict(s, kept=False) for s in trace_report.get("setAside", []) if s["path"] not in called]
    plates, total = plate_summary(verdicts, annotations, sequences, files, args.amino_acid,
                                  assemble_regions)
    # A many-reads reader (nanopore) reports its reads' quality and length per plate.
    read_stats = trace_report.get("readStats")
    if read_stats:
        for row in plates:
            plate = "" if row["plate"] == NO_PLATE else row["plate"]
            row.update(read_stats.get("plates", {}).get(plate, {}))
        total.update(read_stats.get("total", {}))
    if args.out_plates_tsv:
        write_plates(args.out_plates_tsv, plates)
    if args.out_wells_tsv:
        write_wells(args.out_wells_tsv, verdicts, annotations, sequences, properties,
                    (read_stats or {}).get("wells"))

    sides = sides_found(annotations)
    if args.out_sides:
        pathlib.Path(args.out_sides).write_text(json.dumps(sides))

    # scFv reads were split into two domains of one molecule, so their chains are a
    # construct pair; anything else the set pairs by the well is declared.
    if args.out_pairing:
        pairing = "construct" if any(e.get("construct") for e in annotations) else "declared"
        pathlib.Path(args.out_pairing).write_text(json.dumps(pairing))

    summary = {
        "scheme": args.scheme,
        "feature": args.assemble_feature,
        "notNumbered": not_numbered,
        "notAligned": not_aligned,
        "paired": (pairing_applies(annotations, args.chains_declared, args.pair_by_side,
                                   args.pair_min_well_share)
                   or any(e.get("construct") for e in annotations)),
        "sides": sides,
        "unpaired": unpaired,
        "chainMismatch": mismatched,
        "collapse": collapse,
        "wells": verdicts,
        "total": total,
        "reasonHelp": reason_help(args.multi_consensus, settings, args.chains_declared),
    }
    pathlib.Path(args.out).write_text(
        json.dumps({**summary, "annotations": annotations}, indent=2)
    )
    if args.out_consensuses:
        write_consensuses(args.out_consensuses, annotations)
    if args.out_summary:
        pathlib.Path(args.out_summary).write_text(json.dumps(summary, separators=(",", ":")))
    print(
        "%d sequences, %d numbered, %d aligned"
        % (
            len(annotations),
            sum(1 for a in annotations if a["status"] == STATUS_ANNOTATED),
            len(aligned),
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
