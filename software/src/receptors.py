"""The receptor a run is set to, and what that says about a chain.

A run annotates one receptor: antibodies (`IG`) or one kind of T-cell receptor
(`TCRAB`, `TCRGD`). The side names "heavy" and "light" are used for all of them: heavy is
the chain with a D gene (heavy, beta, delta), light the one without (light, alpha, gamma).

Alpha and delta chains share V genes, so ANARCI, which sees mostly V, calls some alpha
chains delta and the other way round. The run's receptor settles the class, and what the
two chains do not share checks it: the J and C genes and the end of the J in the protein.
"""

from typing import Dict, NamedTuple, Optional, Tuple


class Receptor(NamedTuple):
    # ANARCI's chain class of each side.
    heavy: str
    light: str
    # A class ANARCI mixes up with one of the two, and the one it stands for.
    alias: Dict[str, str]
    loci: Tuple[str, ...]
    # What the page calls the sides and the pair.
    heavy_word: str
    light_word: str
    molecule: str
    label: str
    # The chain its alias stands for, in words.
    confused: str = ""

    def sides(self):
        return "%s or %s" % (self.heavy_word, self.light_word)


IG = "IG"
RECEPTORS = {
    IG: Receptor("H", "KL", {}, ("IGH", "IGK", "IGL"),
                 "heavy", "light", "antibody", "Antibody"),
    "TCRAB": Receptor("B", "A", {"D": "A"}, ("TRA", "TRB"),
                      "beta", "alpha", "T-cell receptor", "TCR-αβ", "delta"),
    "TCRGD": Receptor("D", "G", {"A": "D"}, ("TRG", "TRD"),
                      "delta", "gamma", "T-cell receptor", "TCR-γδ", "alpha"),
}

# The D genes a T-cell chain class can have. Alpha and gamma chains have none.
D_LOCUS = {"B": "TRB", "D": "TRD"}
TCR_CLASSES = ("A", "B", "G", "D")
# The J genes that tell alpha from delta.
J_CLASS = {"TRA": "A", "TRD": "D"}
# FR4 (IMGT 118 to 128) of every human and mouse TRDJ gene. No TRAJ gene's FR4 is within
# one residue of these, the closest differ by two.
DELTA_FR4 = ("FGKGTRVTVEP", "FGKGTQLIVEP", "FGTGIKLFVEP", "FGKGTYLEVQQ",
             "FGQGTQVTVEP", "FGTGIELFVEP")


def gene_locus(gene):
    """`TRBV7-9*00` to `TRB`; "" where there is no gene."""
    return (gene or "")[:3].upper() if len(gene or "") >= 4 else ""


def split_buckets(by_bucket, receptor):
    """ANARCI's numbering as (own, other): the chain classes of the run's receptor, an
    aliased class counted as the one it stands for, and the classes left over."""
    run = RECEPTORS[receptor]
    own = {run.heavy: dict(by_bucket.get(run.heavy, {})),
           run.light: dict(by_bucket.get(run.light, {}))}
    other = {}
    for bucket, numbering in by_bucket.items():
        if bucket in own:
            continue
        target = run.alias.get(bucket)
        if target is None:
            other[bucket] = numbering
            continue
        for record, found in numbering.items():
            held = own[target].get(record)
            if held is None or found[2] > held[2]:
                own[target][record] = found
    return own, other


def declared_class(label, classes, receptor):
    """The chain class a file name's label gives, "" for a label `classes` does not know.
    In an antibody run gamma, alpha and delta name a heavy chain (IgG, IgA, IgD)."""
    label = label.strip().lower()
    if receptor == IG and label in ("gamma", "alpha", "delta"):
        return "H"
    return classes.get(label, "")


def alpha_or_delta(j_gene="", c_gene="", fr4="") -> Optional[str]:
    """"A" or "D" for a chain that is one of the two, None where nothing tells.

    A delta FR4 outweighs a TRAJ call: the library of most species has no TRDJ genes, so
    MiXCR can only place a delta chain's J on a TRAJ gene, or on none. An amino-acid set
    has FR4 only. Over a TRAJ call FR4 has to match exactly, as one changed residue can
    bring an alpha FR4 within one of delta's."""
    by_j = J_CLASS.get(gene_locus(j_gene))
    away = (min(sum(a != b for a, b in zip(fr4, known)) for known in DELTA_FR4)
            if len(fr4) >= len(DELTA_FR4[0]) else None)
    if by_j == "D" or away == 0:
        return "D"
    if by_j or J_CLASS.get(gene_locus(c_gene)):
        return by_j or J_CLASS[gene_locus(c_gene)]
    if away is None or away == 2:
        return None
    return "D" if away == 1 else "A"


def contradicted_class(chain_class, receptor, **evidence) -> Optional[str]:
    """The class a chain read as alpha or delta really is, when it is not the run's: a
    delta chain in an alpha/beta run, or an alpha chain in a gamma/delta one. None where
    the evidence (see alpha_or_delta) agrees or does not tell."""
    if receptor == IG or chain_class not in J_CLASS.values():
        return None
    found = alpha_or_delta(**evidence)
    return found if found != chain_class else None


def keep_own_d(hit, chain_class):
    """A MiXCR hit whose D gene is one the chain can have.

    MiXCR looks for the D gene among every locus, and a D is short enough for an
    antibody's to fit a T-cell chain. The best D hit of the chain's own locus is kept;
    without one the chain has no D. The junction lengths and the segments follow it.
    `allDHits` and `allDAlignments` list every D hit, best first.
    """
    own = D_LOCUS.get(chain_class)
    best = hit.get("dHit", "")
    if chain_class not in TCR_CLASSES or best in ("", "-") or gene_locus(best) == own:
        return hit
    out = dict(hit, dGene="", dHit="", dAlignment="",
               vdJunctionLen="no_d_gene", djJunctionLen="no_d_gene")
    markup = [s for s in hit.get("mixcrSegmentsNt", "").split("|") if s and not s.startswith("2:")]
    out["mixcrSegmentsNt"] = "|".join(markup)
    names = [h.split("(")[0] for h in hit.get("allDHits", "").split(",")]
    alignments = hit.get("allDAlignments", "").split(";")
    for name, alignment in zip(names, alignments):
        if own is None or gene_locus(name) != own:
            continue
        out.update(dGene=name.split("*")[0], dHit=name, dAlignment=alignment)
        # MiXCR's own markup holds the other D, so the segments come from the alignments.
        out["mixcrSegmentsNt"] = ""
        spans = [_read_span(a) for a in (hit.get("vAlignment"), alignment, hit.get("jAlignment"))]
        if all(spans):
            (_, v_end), (d_start, d_end), (j_start, _) = spans
            out["vdJunctionLen"] = str(max(0, d_start - v_end))
            out["djJunctionLen"] = str(max(0, j_start - d_end))
        break
    return out


def _read_span(alignment):
    """Where a compact MiXCR alignment (`refFrom|refTo|refSize|from|to|...`) lies on the read."""
    fields = (alignment or "").split(",")[0].split("|")
    try:
        return int(fields[3]), int(fields[4])
    except (IndexError, ValueError):
        return None
