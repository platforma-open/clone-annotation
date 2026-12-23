"""Checks for the reads stage of the nanopore form, src/many_reads.py: the CDR3
grouping (homopolymer exception, count test, distance limit, fold), the rescue of
reads without a valid CDR3 and its tie rule, the dissolve of small clusters, the cut
at the V gene, and the contract's counts.

Needs edlib, as the block's run environment has. Run it from this directory:

    python -m pytest -q test_many_reads.py

Every sequence is invented. The CDR3s are short made-up strings without long runs,
so each test controls exactly which edits separate two of them.
"""

import collections
import json
import math
import os
import pathlib
import random
import shutil
import sys
from decimal import Decimal, localcontext
from fractions import Fraction

import edlib
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
sys.path.insert(0, SRC)

import many_reads as mr  # noqa: E402

# The block's grouping settings (consensus.lib.tengo SPLIT_SETTINGS).
DISTANCE = mr.Distance(3, 0.15)
GROUPING = mr.Grouping()
NO_FOLD = mr.Grouping(fold_under=0)
NO_EXCEPTION = mr.Grouping(homopolymer_min=10 ** 6, fold_under=0)

# A made-up 21-nt CDR3 with no run longer than 2, so its distance limit is 4, and
# another one 13 edits away from it.
BASE = "TGTGCGAGAGTCTACGATTGG"
OTHER = "TCAGTCCATGACAGGTCTTAC"

# Made-up CDR3 ends around a homopolymer case; neither merges with a case's runs.
FLANK_5, FLANK_3 = "TGTGCGAGT", "ACTACTGGC"

# Made-up read sequence around the CDR3s a read holds.
LEFT = "GATCCTAGGCTTACAGTCGA"
MIDDLE = "CCATGAATTCGGTACCAGTA"
RIGHT = "AGCTTGCATGCCTGCAGGTC"

UNDER_BAR = "Consensus under 3 % of the chain's reads"


def edits(a, b):
    return edlib.align(a, b, mode="NW", task="distance")["editDistance"]


def substituted(seq, *positions):
    """`seq` with the base at each position replaced by one that differs from it and
    from its neighbours, so each change is one substitution and no run grows."""
    out = list(seq)
    for p in positions:
        neighbours = {seq[p], out[p - 1] if p else "", seq[p + 1] if p + 1 < len(seq) else ""}
        out[p] = next(b for b in "ACGT" if b not in neighbours)
    return "".join(out)


def homopolymer_case(middle):
    return FLANK_5 + middle + FLANK_3


def read_with(*cdr3s):
    """A made-up read holding the given CDR3s, in that order."""
    return LEFT + MIDDLE.join(cdr3s) + RIGHT


def group_reads(prefix, cdr3, n, bases=None):
    """`n` reads named `<prefix><k>` for split_group: MiXCR called `cdr3`, and the bases
    are `bases` (by default a read holding that CDR3)."""
    bases = bases if bases is not None else read_with(cdr3)
    return [("%s%d" % (prefix, k), bases, "5" * len(bases), cdr3) for k in range(n)]


def summary(made):
    return [(cluster_id, centre, len(reads)) for cluster_id, centre, reads in made]


# --- Homopolymer exception ---------------------------------------------------------


def test_runs_cut_a_sequence_into_maximal_runs():
    assert mr.runs("AAACG") == [("A", 3), ("C", 1), ("G", 1)]
    assert mr.runs("CAAAAGGT") == [("C", 1), ("A", 4), ("G", 2), ("T", 1)]
    assert mr.runs("") == []


@pytest.mark.parametrize("centre, cdr3", [
    pytest.param("CAAAAG", "CAAAAAG", id="run of 4 grows by 1"),
    pytest.param("CAAAAG", "CAAAAAAG", id="run of 4 grows by 2"),
    pytest.param("CAAAAG", "CAAAAAAAG", id="run of 4 grows by 3"),
    pytest.param("CAAAAG", "CAAAG", id="run of 4 shrinks by 1"),
    pytest.param("CAAAAG", "CAAG", id="run of 4 shrinks by 2"),
    pytest.param("CAAAAG", "CAG", id="run of 4 shrinks by 3"),
    pytest.param("CGGGGGGT", "CGGGT", id="run of 6 shrinks by 3"),
    pytest.param("CAAAAGTTTTTC", "CAAAAAGTTTTC", id="two runs change at once"),
    pytest.param("AAAAGTTTTT", "AAAAAGTTTT", id="two runs one base apart change at once"),
])
def test_a_length_change_of_runs_of_4_or_more_in_the_centre_passes(centre, cdr3):
    assert mr.homopolymer_only(homopolymer_case(cdr3), homopolymer_case(centre), 4)


@pytest.mark.parametrize("centre, cdr3", [
    pytest.param("AAAACTGTGCGAGTCTAC", "AAAAACTGTGCGAGTCTAC", id="start grows"),
    pytest.param("AAAACTGTGCGAGTCTAC", "AAACTGTGCGAGTCTAC", id="start shrinks"),
    pytest.param("TGTGCGAGTCTACGTTTT", "TGTGCGAGTCTACGTTTTT", id="end grows"),
    pytest.param("TGTGCGAGTCTACGTTTT", "TGTGCGAGTCTACGTTT", id="end shrinks"),
])
def test_a_run_at_either_end_of_the_cdr3_passes_like_any_other(centre, cdr3):
    assert mr.homopolymer_only(cdr3, centre, 4)


@pytest.mark.parametrize("centre, cdr3", [
    pytest.param("CAAAAG", "CAATAG", id="substitution inside a run"),
    pytest.param("CAAAAG", "CAAAAT", id="substitution next to a run"),
    pytest.param("CAAAAGT", "CAAAAAT", id="substitution that lengthens a run"),
    pytest.param("CAAAG", "CAAAAG", id="run of 3 in the centre grows"),
    pytest.param("CAAAG", "CAAG", id="run of 3 in the centre shrinks"),
    pytest.param("CAAAAG", "CAAAAGG", id="single base in the centre doubles"),
    pytest.param("CAAAAG", "CAAAATG", id="a run appears"),
    pytest.param("CAAAACG", "CAAAAG", id="a run disappears"),
    pytest.param("GAAAACAAAAG", "GAAAAAAAAAG", id="two runs merge"),
    pytest.param("GAAAAAAAAAG", "GAAAACAAAAG", id="a run splits"),
    pytest.param("GAAAACCCCT", "GAAAAACCCT", id="border between two runs of 4 moved by 1"),
    pytest.param("GAAAACCCCT", "GAAAAAAACT", id="border between two runs of 4 moved by 3"),
    pytest.param("GAAAAACCCT", "GAAAACCCCT", id="border moved into a run of 3"),
])
def test_any_other_difference_fails_the_homopolymer_exception(centre, cdr3):
    assert not mr.homopolymer_only(homopolymer_case(cdr3), homopolymer_case(centre), 4)


def test_the_exception_joins_cdr3s_the_count_test_keeps_apart():
    centre, cdr3 = homopolymer_case("CAAAAG"), homopolymer_case("CAAAAAG")
    reads = [centre] * 50 + [cdr3] * 50
    assert len(mr.cluster_cdr3s(reads, DISTANCE, NO_EXCEPTION)[0]) == 2
    centres, member_of = mr.cluster_cdr3s(reads, DISTANCE, NO_FOLD)
    assert len(centres) == 1
    assert member_of[centre] == member_of[cdr3] == 0


@pytest.mark.parametrize("cdr3", ["GAAAAACCCT", "GAAAAAAACT"], ids=["by 1", "by 3"])
def test_a_moved_border_between_runs_stays_apart_in_the_grouping(cdr3):
    centre, cdr3 = homopolymer_case("GAAAACCCCT"), homopolymer_case(cdr3)
    centres, member_of = mr.cluster_cdr3s([centre] * 60 + [cdr3] * 40, DISTANCE, NO_FOLD)
    assert centres == [centre, cdr3]


def test_the_exception_does_not_lift_the_distance_limit():
    # 8 more A's: a homopolymer-only change, but 8 edits from a 32-nt centre (limit 5).
    centre, cdr3 = homopolymer_case("CAAAAAAAAAAAAG"), homopolymer_case("CAAAAG")
    assert mr.homopolymer_only(cdr3, centre, 4)
    assert edits(cdr3, centre) == 8 > DISTANCE.limit(centre) == 5
    centres, _ = mr.cluster_cdr3s([centre] * 50 + [cdr3] * 50, DISTANCE, NO_FOLD)
    assert centres == [centre, cdr3]


# --- Count test and distance limit --------------------------------------------------


def direct_poisson_cdf(n, lam):
    """P(Poisson(lam) <= n), summed term by term in 60-digit decimals."""
    with localcontext() as ctx:
        ctx.prec = 60
        rate = Decimal(repr(lam))
        term = (-rate).exp()
        total = term
        for k in range(1, n + 1):
            term = term * rate / k
            total += term
        return float(total)


@pytest.mark.parametrize("n, lam", [
    (0, 0.5), (2, 3.0), (4, 0.2), (10, 12.03), (35, 20.053), (40, 12.03),
    (1000, 1000.0), (200, 50.0), (0, 500.0),
])
def test_poisson_cdf_matches_a_direct_sum(n, lam):
    assert mr.poisson_cdf(n, lam) == pytest.approx(direct_poisson_cdf(n, lam), rel=1e-9, abs=1e-12)


def test_poisson_cdf_of_a_zero_rate_is_one():
    assert mr.poisson_cdf(0, 0.0) == 1.0
    assert mr.poisson_cdf(3, 0.0) == 1.0


def joins_by_rule(centre_reads, reads, substitutions, indels):
    """The count test as stated: lambda = centre reads x the product over the edits of
    (Phred 7 error + 1e-3 per substitution, + 1e-5 per indel); the CDR3 joins when
    P(Poisson(lambda) <= its reads) < 1 - 1e-3."""
    error = 10 ** -0.7
    lam = centre_reads * (error + 1e-3) ** substitutions * (error + 1e-5) ** indels
    return direct_poisson_cdf(reads, lam) < 1 - 1e-3


def fewest_reads_kept_apart(centre_reads, substitutions, indels):
    reads = 0
    while joins_by_rule(centre_reads, reads, substitutions, indels):
        reads += 1
    return reads


ONE_DELETION = BASE[:10] + BASE[11:]
JOINERS = {
    (1, 0): substituted(BASE, 10),
    (0, 1): ONE_DELETION,
    (2, 0): substituted(BASE, 4, 10),
    (1, 1): substituted(ONE_DELETION, 4),
}


# 105 and 274 centre reads put a substitution's and an indel's limit on different read
# counts, so a background applied to the wrong kind of edit shows.
@pytest.mark.parametrize("centre_reads, kinds", [
    (105, (1, 0)), (105, (0, 1)), (274, (2, 0)), (274, (1, 1)),
])
def test_a_cdr3_joins_its_centre_only_while_its_reads_fit_read_errors(centre_reads, kinds):
    cdr3 = JOINERS[kinds]
    assert mr.edit_kinds(cdr3, BASE) == kinds
    limit = fewest_reads_kept_apart(centre_reads, *kinds)
    assert 0 < limit < centre_reads
    _, joined = mr.cluster_cdr3s([BASE] * centre_reads + [cdr3] * (limit - 1), DISTANCE, NO_FOLD)
    assert joined[cdr3] == 0
    centres, apart = mr.cluster_cdr3s([BASE] * centre_reads + [cdr3] * limit, DISTANCE, NO_FOLD)
    assert centres == [BASE, cdr3]
    assert apart[cdr3] == 1


def test_equal_counts_join_while_they_fit_read_errors():
    cdr3 = substituted(BASE, 10)
    # 4 and 4 reads: P(Poisson(0.80) <= 4) = 0.9986, under 0.999.
    # 5 and 5 reads: P(Poisson(1.00) <= 5) = 0.9994.
    centres, _ = mr.cluster_cdr3s([BASE] * 4 + [cdr3] * 4, DISTANCE, NO_FOLD)
    assert len(centres) == 1
    centres, _ = mr.cluster_cdr3s([BASE] * 5 + [cdr3] * 5, DISTANCE, NO_FOLD)
    assert len(centres) == 2


def test_a_cdr3_joins_the_closest_centre_that_accepts_it():
    second = substituted(BASE, 4, 10)
    cdr3 = substituted(BASE, 4, 10, 16)
    assert (edits(second, BASE), edits(cdr3, BASE), edits(cdr3, second)) == (2, 3, 1)
    centres, member_of = mr.cluster_cdr3s(
        [BASE] * 1000 + [second] * 900 + [cdr3] * 5, DISTANCE, NO_FOLD)
    assert centres == [BASE, second]
    assert member_of[cdr3] == 1


def test_between_equally_close_centres_a_cdr3_joins_the_earlier():
    second = substituted(BASE, 1, 2, 3, 4, 5, 6)
    cdr3 = substituted(BASE, 1, 2, 3)
    assert (edits(cdr3, BASE), edits(cdr3, second)) == (3, 3)
    centres, member_of = mr.cluster_cdr3s(
        [BASE] * 1000 + [second] * 900 + [cdr3] * 5, DISTANCE, NO_FOLD)
    assert centres == [BASE, second]
    assert member_of[cdr3] == 0


def test_the_distance_limit_is_3_or_15_percent_of_the_centre_rounded_up():
    for length in range(1, 200):
        expected = max(3, math.ceil(Fraction(15, 100) * length))
        assert DISTANCE.limit("A" * length) == expected, length
    assert [DISTANCE.limit("A" * n) for n in (20, 21, 33, 34, 40, 60)] == [3, 4, 5, 6, 6, 9]


@pytest.mark.parametrize("centre, inside, outside", [
    pytest.param(BASE[:20], (4, 10, 16), (4, 10, 16, 7), id="20 nt, limit 3"),
    pytest.param(BASE, (4, 10, 16, 7), (4, 10, 16, 7, 13), id="21 nt, limit 4"),
])
def test_a_cdr3_joins_only_within_the_centres_distance_limit(centre, inside, outside):
    limit = DISTANCE.limit(centre)
    near, far = substituted(centre, *inside), substituted(centre, *outside)
    assert (edits(near, centre), edits(far, centre)) == (limit, limit + 1)
    centres, member_of = mr.cluster_cdr3s([centre] * 1000 + [near], DISTANCE, NO_FOLD)
    assert centres == [centre]
    assert member_of[near] == 0
    centres, member_of = mr.cluster_cdr3s([centre] * 1000 + [far], DISTANCE, NO_FOLD)
    assert centres == [centre, far]


# --- Fold, rescue, tie rule, dissolve -----------------------------------------------


def test_a_small_cluster_folds_into_a_large_one_within_its_distance():
    # 2 reads 3 substitutions away are too many for read errors of 10 reads.
    small = substituted(BASE, 4, 10, 16)
    reads = [BASE] * 10 + [small] * 2
    assert mr.cluster_cdr3s(reads, DISTANCE, NO_FOLD)[0] == [BASE, small]
    centres, member_of = mr.cluster_cdr3s(reads, DISTANCE, GROUPING)
    assert centres == [BASE, None]
    assert member_of == {BASE: 0, small: 0}


def test_a_small_cluster_folds_into_the_nearest_large_one():
    small = substituted(BASE, 4, 10, 16, 7)
    near = substituted(small, 13, 1)
    assert (edits(small, BASE), edits(small, near), edits(near, BASE)) == (4, 2, 6)
    centres, member_of = mr.cluster_cdr3s([BASE] * 4 + [near] * 3 + [small] * 2, DISTANCE, GROUPING)
    assert centres == [BASE, near, None]
    assert member_of[small] == 1


def test_a_small_cluster_as_near_to_two_large_ones_folds_into_the_larger():
    small = substituted(BASE, 4, 10, 16)
    other = substituted(small, 1, 7, 13)
    # 5 reads one substitution from `other` join it, so its cluster (13 reads) is
    # larger than BASE's (10) though BASE was its own centre first.
    other_variant = substituted(other, 19)
    assert (edits(small, BASE), edits(small, other), edits(other, BASE)) == (3, 3, 6)
    assert edits(other_variant, other) == 1
    assert edits(other_variant, BASE) > DISTANCE.limit(BASE)
    centres, member_of = mr.cluster_cdr3s(
        [BASE] * 10 + [other] * 8 + [other_variant] * 5 + [small] * 2, DISTANCE, GROUPING)
    assert centres == [BASE, other, None]
    assert member_of[other_variant] == member_of[small] == 1


def test_a_small_cluster_as_near_to_two_equal_ones_folds_into_the_earlier():
    small = substituted(BASE, 4, 10, 16)
    other = substituted(small, 1, 7, 13)
    # With equal reads, the centre that sorts first is created first.
    centres, member_of = mr.cluster_cdr3s(
        [BASE] * 5 + [other] * 5 + [small] * 2, DISTANCE, GROUPING)
    assert centres == sorted([BASE, other]) + [None]
    assert member_of[small] == 0


def test_a_small_cluster_with_no_large_one_within_distance_stays():
    centres, member_of = mr.cluster_cdr3s([BASE] * 10 + [OTHER] * 2, DISTANCE, GROUPING)
    assert centres == [BASE, OTHER]
    assert member_of[OTHER] == 1


def test_a_valid_cdr3_has_at_least_15_bases_all_acgtn():
    assert mr.is_valid_cdr3("TGTGCAAGAGACTGG")
    assert mr.is_valid_cdr3("TGTGCAAGNGACTGG")
    assert not mr.is_valid_cdr3("TGTGCAAGAGACTG")
    assert not mr.is_valid_cdr3("TGTGCAAGAGACTGR")
    assert not mr.is_valid_cdr3("")


def test_a_read_holding_a_centre_exactly_joins_it():
    assert mr.rescue(read_with(OTHER), [BASE, OTHER], DISTANCE) == (1, None)


def test_an_exact_match_wins_over_a_near_one():
    read = read_with(substituted(BASE, 10), OTHER)
    assert mr.rescue(read, [BASE, OTHER], DISTANCE, [5, 5], 3) == (1, None)


def test_without_an_exact_match_the_centre_with_the_fewest_edits_wins():
    read = read_with(substituted(BASE, 4, 10), substituted(OTHER, 9))
    assert mr.rescue(read, [BASE, OTHER], DISTANCE, [5, 5], 3) == (1, None)


def test_a_read_joins_a_centre_only_within_its_distance_limit():
    inside = read_with(substituted(BASE, 4, 10, 16, 7))
    outside = read_with(substituted(BASE, 4, 10, 16, 7, 13))
    assert mr.rescue(inside, [BASE, OTHER], DISTANCE) == (0, None)
    assert mr.rescue(outside, [BASE, OTHER], DISTANCE) == (None, mr.NO_MATCH)


def test_a_folded_cluster_takes_no_reads():
    assert mr.rescue(read_with(OTHER), [BASE, None, OTHER], DISTANCE) == (2, None)
    assert mr.rescue(read_with(BASE), [None, OTHER], DISTANCE) == (None, mr.NO_MATCH)


@pytest.mark.parametrize("read", [
    pytest.param(read_with(BASE, OTHER), id="both exact"),
    pytest.param(read_with(substituted(BASE, 10), substituted(OTHER, 9)), id="one edit each"),
])
@pytest.mark.parametrize("support, tie_min_reads, expected", [
    pytest.param([5, 2], 3, (0, None), id="joins the only cluster with 3 or more reads"),
    pytest.param([2, 5], 3, (1, None), id="whichever of the two it is"),
    pytest.param([3, 2], 3, (0, None), id="3 reads are enough"),
    pytest.param([5, 5], 3, (None, mr.TIE), id="two clusters with enough reads"),
    pytest.param([2, 2], 3, (None, mr.TIE), id="neither has enough reads"),
    pytest.param([5, 2], 0, (None, mr.TIE), id="rule off"),
])
def test_a_tie_is_settled_by_each_clusters_reads_with_a_cdr3(read, support, tie_min_reads,
                                                             expected):
    assert mr.rescue(read, [BASE, OTHER], DISTANCE, support, tie_min_reads) == expected


def test_a_single_match_joins_whatever_its_clusters_reads():
    assert mr.rescue(read_with(BASE), [BASE, OTHER], DISTANCE, [1, 5], 3) == (0, None)


def test_a_group_without_a_valid_cdr3_stays_whole():
    reads = group_reads("a", "", 2) + group_reads("b", BASE[:9], 1, read_with(BASE))
    made, left_out, whole = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert whole
    assert left_out == {}
    assert made == [("g_all", "", reads)]


def test_reads_without_a_valid_cdr3_are_rescued_into_clusters_or_left_out():
    reads = (group_reads("x", BASE, 5) + group_reads("y", OTHER, 4)
             + group_reads("r", "", 1, read_with(substituted(OTHER, 9)))
             + group_reads("s", BASE[:9], 1, read_with(BASE))
             + group_reads("t", "", 1, read_with(BASE, OTHER))
             + group_reads("n", "", 1, read_with(MIDDLE)))
    made, left_out, whole = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert not whole
    assert summary(made) == [("g_c001", BASE, 6), ("g_c002", OTHER, 5)]
    assert left_out == {"t0": mr.TIE, "n0": mr.NO_MATCH}


def test_a_cluster_under_the_dissolve_cut_off_is_left_out():
    reads = group_reads("x", BASE, 5) + group_reads("y", OTHER, 2)
    made, left_out, whole = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert not whole
    assert summary(made) == [("g_c001", BASE, 5)]
    assert left_out == {"y0": mr.SMALL_CLUSTER, "y1": mr.SMALL_CLUSTER}


def test_rescued_reads_count_toward_the_dissolve_cut_off():
    reads = (group_reads("x", BASE, 5) + group_reads("y", OTHER, 2)
             + group_reads("r", "", 1, read_with(OTHER)))
    made, left_out, _ = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert summary(made) == [("g_c001", BASE, 5), ("g_c002", OTHER, 3)]
    assert left_out == {}


def test_a_small_cluster_near_a_large_one_folds_instead_of_dissolving():
    near = substituted(BASE, 4, 10, 16)
    reads = group_reads("x", BASE, 5) + group_reads("n", near, 2)
    made, left_out, _ = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert summary(made) == [("g_c001", BASE, 7)]
    assert left_out == {}


def test_dissolve_off_keeps_small_clusters():
    reads = group_reads("x", BASE, 5) + group_reads("y", OTHER, 2)
    made, left_out, _ = mr.split_group("g", reads, DISTANCE, 0, GROUPING, 3)
    assert summary(made) == [("g_c001", BASE, 5), ("g_c002", OTHER, 2)]
    assert left_out == {}


def test_a_group_whose_clusters_all_dissolve_stays_whole_with_every_read():
    # 2 + 2 reads with a CDR3 and one read holding both, left out as a tie.
    reads = (group_reads("x", BASE, 2) + group_reads("y", OTHER, 2)
             + group_reads("t", "", 1, read_with(BASE, OTHER)))
    made, left_out, whole = mr.split_group("g", reads, DISTANCE, 3, GROUPING, 3)
    assert whole
    assert left_out == {}
    assert made == [("g_all", "", reads)]


# --- Contract -----------------------------------------------------------------------


def write_consensuses(path, records):
    """mitool's exported consensuses: a header `@<index> W=<reads> CELL|<cluster>`."""
    with open(path, "w") as out:
        for index, (cluster, weight, bases) in enumerate(records):
            out.write("@%d W=%s CELL|%s\n%s\n+\n%s\n"
                      % (index, weight, cluster, bases, "5" * len(bases)))


def bar_split():
    """Pool p00000: 100 heavy reads, 20 kappa and 3,000 lambda; pool p00001: 20 kappa."""
    clusters = {
        "p00000_IGH_c001": ("p00000_IGH", 95, {"f1": 95}),
        "p00000_IGH_c002": ("p00000_IGH", 5, {"f1": 5}),
        "p00000_IGK_c001": ("p00000_IGK", 20, {"f1": 20}),
        "p00000_IGL_c001": ("p00000_IGL", 3000, {"f1": 3000}),
        "p00001_IGK_c001": ("p00001_IGK", 20, {"f2": 20}),
    }
    groups = collections.defaultdict(int)
    for group, reads, _ in clusters.values():
        groups[group] += reads
    return {
        "groups": {group: {"pool": group[:6], "locus": group[7:], "counted": counted}
                   for group, counted in groups.items()},
        "clusters": {cluster: {"group": group, "reads": reads, "files": files, "assembled": True}
                     for cluster, (group, reads, files) in clusters.items()},
    }


def test_the_share_bar_counts_kappa_and_lambda_together(tmp_path):
    path = tmp_path / "consensus.fastq"
    write_consensuses(path, [
        ("p00000_IGL_c001", "2990", "CCCC"),
        # 20 of the pool's 3,020 light reads: under 3 %.
        ("p00000_IGK_c001", "20", "AAAA"),
        ("p00000_IGH_c001", "90", "GGGG"),
        # 5 of the pool's 100 heavy reads: heavy counts on its own.
        ("p00000_IGH_c002", "5", "TTTT"),
        # 20 of its own pool's 20 light reads.
        ("p00001_IGK_c001", "20.0", "ACGT"),
    ])
    split = bar_split()
    by_pool, support = mr.read_consensuses(path, split, 0.03)
    assert [(c["locus"], c["readSupport"]) for c in by_pool["p00000"]] == [
        ("IGL", 2990), ("IGH", 90), ("IGH", 5)]
    assert [(c["locus"], c["readSupport"]) for c in by_pool["p00001"]] == [("IGK", 20)]
    assert support["p00000_IGK_c001"] == {"built": 20, "kept": 0}
    assert support["p00000_IGL_c001"] == {"built": 2990, "kept": 2990}
    # The dropped kappa consensus's reads count under the bar.
    unused = mr.unused_reads(split, support, 0.03)
    assert dict(unused["f1"]) == {UNDER_BAR: 20, mr.LEFT_OUT: 15}
    assert "f2" not in unused


def test_unused_reads_by_reason_shared_over_a_pooled_wells_files():
    split = {"clusters": {
        # A whole group of 2 reads: not assembled.
        "p00000_IGH_all": {"group": "p00000_IGH", "reads": 2, "files": {"f1": 2},
                           "assembled": False},
        # Assembled, but mitool made no consensus.
        "p00001_IGH_c001": {"group": "p00001_IGH", "reads": 7, "files": {"f2": 7},
                            "assembled": True},
        # Two files of one well: 1 read left out of the consensus, 9 under the bar.
        "p00002_IGH_c001": {"group": "p00002_IGH", "reads": 10, "files": {"f3": 5, "f4": 5},
                            "assembled": True},
        # Every read in a kept consensus.
        "p00003_IGH_c001": {"group": "p00003_IGH", "reads": 6, "files": {"f5": 6},
                            "assembled": True},
    }}
    support = {"p00002_IGH_c001": {"built": 9, "kept": 0},
               "p00003_IGH_c001": {"built": 6, "kept": 6}}
    unused = mr.unused_reads(split, support, 0.03)
    assert {f: dict(c) for f, c in unused.items()} == {
        "f1": {mr.TOO_FEW: 2},
        "f2": {mr.LEFT_OUT: 7},
        "f3": {mr.LEFT_OUT: 1, UNDER_BAR: 4},
        "f4": {UNDER_BAR: 5},
    }


@pytest.mark.parametrize("total, capacity, expected", [
    (1, {"f3": 5, "f4": 5}, {"f3": 1, "f4": 0}),
    (3, {"a": 1, "b": 0, "c": 2}, {"a": 1, "b": 0, "c": 2}),
    (7, {"a": 3, "b": 3, "c": 3}, {"a": 3, "b": 2, "c": 2}),
    (10, {"a": 30, "b": 10}, {"a": 8, "b": 2}),
    (5, {"a": 1, "b": 6}, {"a": 1, "b": 4}),
    (0, {"a": 3}, {}),
    (4, {}, {}),
])
def test_share_out_splits_whole_reads_by_largest_remainder(total, capacity, expected):
    shares = mr.share_out(total, capacity)
    assert shares == expected
    assert sum(shares.values()) == (total if capacity else 0)


def consensus(locus, reads):
    return {"bases": "ACGT", "quality": "5555", "readSupport": reads, "locus": locus}


def contract_of(tmp_path, monkeypatch, dropped, counted=0):
    """The report of one pool of one file that gave no consensus."""
    monkeypatch.chdir(tmp_path)
    counts = {"reads": counted + sum(dropped.values()), "counted": counted, "dropped": dropped}
    for name, content in (
            ("plan.json", [{"plate": "P1", "well": "A1", "chain": "", "files": ["f1"]}]),
            ("manifest.json", {"f1": {"path": "a.fastq", "plate": "P1"}}),
            ("split.json", {"files": {"f1": counts}, "pools": {}, "groups": {}, "clusters": {},
                            "receptor": "IG"})):
        pathlib.Path(name).write_text(json.dumps(content))
    write_consensuses("consensus.fastq", [])
    assert mr.main(["many_reads.py", "contract", "consensus.fastq", "plan.json", "manifest.json",
                    "split.json"] + CONTRACT_ARGS) == 0
    return json.loads(pathlib.Path("report.json").read_text())


def test_a_well_full_of_another_receptor_says_so(tmp_path, monkeypatch):
    report = contract_of(tmp_path, monkeypatch, {mr.OTHER_RECEPTOR: 20, mr.LOW_QUALITY: 3})
    assert report["sequences"][0]["otherReceptor"] is True
    assert [s["reason"] for s in report["sequences"] + report["setAside"]] == ["Other receptor"] * 2


def test_a_few_reads_of_another_receptor_do_not_name_the_well(tmp_path, monkeypatch):
    for dropped, counted in (({mr.OTHER_RECEPTOR: 3, mr.LOW_QUALITY: 20}, 0),
                             ({mr.OTHER_RECEPTOR: 3}, 4), ({}, 0)):
        report = contract_of(tmp_path, monkeypatch, dropped, counted)
        assert "otherReceptor" not in report["sequences"][0]
        assert report["sequences"][0]["reason"] == "No consensus"


def sides_of(*pools):
    """declared_sides over pools given as (chain, pair key, [(locus, consensus reads)],
    {side: counted reads})."""
    plan, by_pool, side_reads = [], {}, {}
    for index, (chain, pair_key, found, counted) in enumerate(pools):
        plan.append({"chain": chain, "pairKey": pair_key})
        if found:
            by_pool[mr.POOL_ID % index] = [consensus(locus, n) for locus, n in found]
        side_reads[mr.POOL_ID % index] = collections.Counter(counted)
    return mr.declared_sides(plan, by_pool, side_reads)


def test_a_named_chain_is_called_when_the_file_holds_a_consensus_of_it():
    assert sides_of(("H", "P1|A1", [("IGH", 90), ("IGK", 5)], {"heavy": 95, "light": 6})) == {
        0: ("heavy", "")}
    assert sides_of(("L", "P1|A1", [("IGL", 40)], {"light": 42})) == {0: ("light", "")}


def test_a_named_chain_in_the_minority_is_still_called_and_noted():
    assert sides_of(("H", "P1|A1", [("IGK", 90), ("IGH", 8)], {"heavy": 9, "light": 95})) == {
        0: ("heavy", "minority")}


def test_a_named_chain_without_a_consensus_gives_the_largest_side_noted_absent():
    assert sides_of(("H", "P1|A1", [("IGK", 90)], {"heavy": 2, "light": 95})) == {
        0: ("light", "absent")}


def test_two_files_of_a_well_each_holding_the_others_chain_are_a_swap():
    assert sides_of(
        ("H", "P1|A1", [("IGK", 90), ("IGH", 5)], {"heavy": 6, "light": 95}),
        ("L", "P1|A1", [("IGH", 80), ("IGK", 4)], {"heavy": 85, "light": 5}),
    ) == {0: ("light", "swap"), 1: ("heavy", "swap")}


def test_only_one_file_holding_the_other_chain_is_no_swap():
    assert sides_of(
        ("H", "P1|A1", [("IGK", 90), ("IGH", 5)], {"heavy": 6, "light": 95}),
        ("L", "P1|A1", [("IGK", 70)], {"light": 72}),
    ) == {0: ("heavy", "minority"), 1: ("light", "")}


def test_files_of_different_wells_are_never_a_swap():
    assert sides_of(
        ("H", "P1|A1", [("IGK", 90), ("IGH", 5)], {"heavy": 6, "light": 95}),
        ("L", "P1|A2", [("IGH", 80), ("IGK", 4)], {"heavy": 85, "light": 5}),
    ) == {0: ("heavy", "minority"), 1: ("light", "minority")}


def test_a_chain_name_that_cant_be_read_gets_the_largest_side():
    assert sides_of(("X9", "P1|A1", [("IGK", 90), ("IGH", 8)], {"heavy": 9, "light": 95})) == {
        0: ("light", "")}


def test_pools_without_a_chain_or_a_consensus_get_no_declared_side():
    assert sides_of(("H", "P1|A1", [], {}), ("", "P1|A2", [("IGH", 50)], {"heavy": 50})) == {}


# The arguments the workflow passes (reader-fastq-ont.lib.tengo, consensus-clusters.tpl.tengo),
# with SPLIT_SETTINGS and MIN_READS of consensus.lib.tengo.
SPLIT_ARGS = ["--distance-floor", "3", "--distance-share", "0.15", "--count-test-quality", "7",
              "--background-substitution", "0.001", "--background-indel", "0.00001",
              "--count-test-power", "0.001", "--homopolymer-min", "4", "--fold-under", "3",
              "--dissolve-under", "5", "--min-reads", "5", "--tie-min-reads", "5",
              "--min-read-quality", "10", "--plan", "plan.json", "--cut-at-v"]
CONTRACT_ARGS = ["--min-share", "0.03", "--min-side-reads", "10", "--min-side-share", "0.1"]


def write_read_set(directory):
    """A tiny made-up nanopore set of plate P1: well A1 without a chain name, pooled
    from files f1 and f2, and well A2 with a file named H (f3) and one named L (f4)
    whose chains are swapped. Writes the files, the plan, the manifest and MiXCR's
    per-read table; returns each read's bases and quality as they should reach its
    cluster, cut at the V gene, by (file, record)."""
    rng = random.Random(7)

    def made_up(n):
        return "".join(rng.choice("ACGT") for _ in range(n))

    adapter = made_up(25)
    v_genes = {locus: made_up(220) for locus in ("IGH", "IGK", "IGL")}
    tails = {locus: made_up(120) for locus in v_genes}
    cdr3s = {"X": "TGTGCAAGA" + made_up(21) + "TGG", "Y": "TGTGCAAGA" + made_up(21) + "TGG",
             "Z": "TGTGCAAGA" + made_up(21) + "TGG", "K": "TGTCAGCAG" + made_up(15) + "TTC"}
    files = collections.defaultdict(list)
    after_cut = {}

    def add(file_id, locus, clone=None, n=1, called=None, extra="", reverse=False,
            low_quality=False, v_hit=None, j_hit=None, aligned=True, target=None):
        for _ in range(n):
            middle = cdr3s[clone] if clone else made_up(30)
            oriented = adapter + v_genes[locus] + middle + extra + tails[locus]
            quality = ("#" * len(oriented) if low_quality
                       else "".join(chr(53 + i % 10) for i in range(len(oriented))))
            row = None
            if aligned:
                row = {"bestVHit": locus + "V1-1*00" if v_hit is None else v_hit,
                       "bestJHit": locus + "J1*00" if j_hit is None else j_hit,
                       "bestCHit": "",
                       "nSeqCDR3": middle if called is None else called,
                       "targetSequences": target or oriented,
                       "bestVAlignment": "10|230|300|%d|%d|SG10A|900" % (len(adapter),
                                                                         len(adapter) + 220)}
            after_cut[(file_id, len(files[file_id]))] = (oriented[len(adapter):],
                                                         quality[len(adapter):])
            if reverse:
                oriented, quality = oriented.translate(mr.COMPLEMENT)[::-1], quality[::-1]
            files[file_id].append((oriented, quality, row))

    # Well A1: one heavy clone over both files, the second file on the other strand.
    add("f1", "IGH", "X", n=110)
    add("f2", "IGH", "X", n=60, reverse=True)
    add("f1", "IGH", "Y", n=5)                              # under 3 % of the heavy reads
    add("f1", "IGH", "X", n=5, called="")                   # rescued
    add("f2", "IGH", "X", n=2, called=cdr3s["X"][:9])       # too short a CDR3: rescued
    add("f1", "IGH", n=2, called="")                        # no CDR3 group in the read
    add("f2", "IGH", "Z", n=2)                              # dissolved
    add("f2", "IGH", "X", called="", extra=cdr3s["Y"])      # matches X and Y equally
    add("f1", "IGK", "K", n=20)
    add("f2", "IGK", "K", called="", reverse=True)          # rescued
    add("f1", "IGL", n=2, called="")                        # a whole group of 2 reads
    add("f1", "IGH", "X", n=3, low_quality=True)
    add("f2", "IGH", "X", n=2, v_hit="")
    add("f2", "IGH", "X", n=2, j_hit="")
    add("f1", "IGH", "X", j_hit="IGKJ1*00")
    add("f1", "IGH", "X", aligned=False)
    add("f2", "IGH", called="", target=made_up(300))        # MiXCR's target is not in the read
    # Well A2: the file named H holds mostly kappa, the one named L mostly heavy.
    add("f3", "IGK", "K", n=30)
    add("f3", "IGH", "X", n=5)
    add("f3", "IGH", "X", aligned=False)
    add("f4", "IGH", "X", n=30)
    add("f4", "IGK", "K", n=5)

    directory = pathlib.Path(directory)
    (directory / "files").mkdir()
    for file_id, records in files.items():
        with open(directory / "files" / file_id, "w") as out:
            for n, (bases, quality, _) in enumerate(records):
                out.write("@read%d\n%s\n+\n%s\n" % (n, bases, quality))
    plan = [{"plate": "P1", "well": "A1", "chain": "", "pairKey": "P1|A1", "files": ["f1", "f2"]},
            {"plate": "P1", "well": "A2", "chain": "H", "pairKey": "P1|A2", "files": ["f3"]},
            {"plate": "P1", "well": "A2", "chain": "L", "pairKey": "P1|A2", "files": ["f4"]}]
    manifest = {f: {"path": "%s.fastq" % f, "plate": "P1"} for f in files}
    (directory / "plan.json").write_text(json.dumps(plan))
    (directory / "manifest.json").write_text(json.dumps(manifest))

    columns = ["readId", "bestVHit", "bestJHit", "bestCHit", "nSeqCDR3", "targetSequences",
               "bestVAlignment"]
    lines = ["\t".join(columns)]
    index = 0
    for pool in plan:
        for file_id in pool["files"]:
            for _, _, row in files[file_id]:
                if row is not None:
                    lines.append("\t".join([str(index)] + [row[c] for c in columns[1:]]))
                index += 1
    (directory / "alignments.tsv").write_text("\n".join(lines) + "\n")
    return after_cut


def write_fake_consensuses():
    """mitool's part: one consensus per assembled cluster, from its first read, built
    from all of its reads but one."""
    split = json.loads(pathlib.Path("split.json").read_text())
    records = []
    for cluster_id, cluster in sorted(split["clusters"].items()):
        if cluster["assembled"]:
            bases = pathlib.Path(mr.CLUSTER_FILE % cluster_id).read_text().splitlines()[1]
            records.append((cluster_id, str(cluster["reads"] - 1), bases))
    write_consensuses("consensus.fastq", records)


def run_reads_stage(directory, monkeypatch):
    monkeypatch.chdir(directory)
    assert mr.main(["many_reads.py", "pools", "files", "plan.json"]) == 0
    assert mr.main(["many_reads.py", "split", "reads.fastq", "alignments.tsv"] + SPLIT_ARGS) == 0
    write_fake_consensuses()
    assert mr.main(["many_reads.py", "contract", "consensus.fastq", "plan.json", "manifest.json",
                    "split.json"] + CONTRACT_ARGS) == 0


def test_every_files_reads_are_used_or_dropped_for_one_reason(tmp_path, monkeypatch):
    write_read_set(tmp_path)
    run_reads_stage(tmp_path, monkeypatch)
    split = json.loads((tmp_path / "split.json").read_text())
    report = json.loads((tmp_path / "report.json").read_text())

    reads = {"f1": 149, "f2": 71, "f3": 36, "f4": 35}
    for file_id, counts in split["files"].items():
        assert counts["reads"] == reads[file_id]
        assert counts["counted"] + sum(counts["dropped"].values()) == counts["reads"], file_id
    rows = {row["id"]: row for row in report["reads"]}
    for file_id, row in rows.items():
        assert row["reads"] == reads[file_id]
        assert row["counted"] + sum(row["dropped"].values()) == row["reads"], file_id

    # The pooled well's left-out reads go to the file with the larger share of the cluster.
    assert {f: row["dropped"] for f, row in rows.items()} == {
        "f1": {mr.LOW_QUALITY: 3, mr.NO_MATCH: 2, mr.CHAINS_DIFFER: 1, mr.NOT_ALIGNED: 1,
               mr.TOO_FEW: 2, mr.LEFT_OUT: 3, UNDER_BAR: 4},
        "f2": {mr.NO_V: 2, mr.NO_J: 2, mr.NO_STRAND: 1, mr.TIE: 1, mr.SMALL_CLUSTER: 2},
        "f3": {mr.NOT_ALIGNED: 1, mr.LEFT_OUT: 2},
        "f4": {mr.LEFT_OUT: 2},
    }
    # Used reads add up to the reads of the kept consensuses.
    kept = sum(c["readSupport"] for s in report["sequences"] for c in s.get("candidates", []))
    assert sum(row["counted"] for row in rows.values()) == kept == 262

    assert [(s["id"], s["side"]) for s in report["sequences"]] == [
        ("s00000.h", "heavy"), ("s00000.l", "light"), ("s00001", "light"), ("s00002", "heavy")]


# --- Cut at the V gene --------------------------------------------------------------


ALIGNED_TARGET = ("GACTTCAGCTAGGTCAATCGGATCCTTAGCAGTACGTTGACCATGGTCAGATCGACTTGC"
                  "AAGTCCAGTAGCTAACGTTA")


def test_read_alignments_reads_its_columns_by_name(tmp_path):
    target = ALIGNED_TARGET
    columns = ["bestJHit", "readId", "nSeqCDR3", "refPoints", "bestVAlignment",
               "targetSequences", "bestCHit", "bestVHit"]
    rows = [
        # J, readId, CDR3, extra, V alignment, targets, C, V
        ["IGHJ4*00", "0", "tgtgcgagagtctacgattgg", "x",
         "10|230|300|25|245|SG10A|900,3|9|300|0|6||5",
         target.lower() + ",GGGGCCCC", "", "IGHV3-23*00"],
        ["IGHJ4*00", "1", "", "", "", target, "", ""],
        ["", "2", "", "", "", target, "IGKC*00", "IGKV1-39*00"],
        ["", "3", "", "", "", target, "", "IGKV1-39*00"],
        ["IGLJ2*00", "4", "", "", "", target, "", "IGKV1-39*00"],
        ["IGHJ4*00", "5", "", "", "10|230|300|500|720||900", target, "", "IGHV3-23*00"],
    ]
    path = tmp_path / "alignments.tsv"
    path.write_text("\n".join("\t".join(r) for r in [columns] + rows) + "\n")
    found = mr.read_alignments(path)
    head, length = target[:40], len(target)
    assert found[0] == ("IGH", "", BASE, head, length, 25, target[25:55])
    assert found[1] == ("", mr.NO_V, "", head, length, None, "")
    assert found[2] == ("IGK", "", "", head, length, None, "")
    assert found[3] == ("", mr.NO_J, "", head, length, None, "")
    assert found[4] == ("", mr.CHAINS_DIFFER, "", head, length, None, "")
    # A V start past the end of the target is no V start.
    assert found[5] == ("IGH", "", "", head, length, None, "")


def test_read_alignments_keeps_the_run_s_receptor_and_tells_delta_by_its_j(tmp_path):
    columns = ["bestJHit", "readId", "nSeqCDR3", "refPoints", "bestVAlignment",
               "targetSequences", "bestCHit", "bestVHit"]
    rows = [[j, str(i), "", "", "", ALIGNED_TARGET, "", v] for i, (v, j) in enumerate([
        ("TRAV29DV5*00", "TRDJ1*00"), ("TRAV29DV5*00", "TRAJ33*00"),
        ("TRBV7-9*00", "TRBJ2-1*00"), ("IGHV3-23*00", "IGHJ4*00"),
        ("TRBV7-9*00", "TRAJ33*00")])]
    path = tmp_path / "alignments.tsv"
    path.write_text("\n".join("\t".join(r) for r in [columns] + rows) + "\n")

    def loci(receptor):
        return [found[0] or found[1] for found in mr.read_alignments(path, receptor).values()]

    other, differ = mr.OTHER_RECEPTOR, mr.CHAINS_DIFFER
    assert loci("TCRGD") == ["TRD", other, other, other, differ]
    assert loci("TCRAB") == [other, "TRA", "TRB", other, differ]
    assert loci("IG") == [other, other, other, "IGH", differ]


def test_read_alignments_of_an_empty_table_is_empty(tmp_path):
    path = tmp_path / "alignments.tsv"
    path.write_text("")
    assert mr.read_alignments(path) == {}


V_ADAPTER = "ACGTTCAGGTACCTTGACGA"
V_READ = V_ADAPTER + ALIGNED_TARGET + "TGTGCGAGAGTCTACGATTGG"
V_QUALITY = "".join(chr(33 + i % 40) for i in range(len(V_READ)))
V_START = len(V_ADAPTER)
V_KMER = V_READ[V_START:V_START + 30]


def test_the_cut_uses_mixcrs_point_when_its_target_is_the_read():
    assert mr.cut_at_v(V_READ, V_QUALITY, V_READ[:40], len(V_READ), V_START, V_KMER) == (
        V_READ[V_START:], V_QUALITY[V_START:])
    # The point is MiXCR's own, whatever the 30 nt after it.
    assert mr.cut_at_v(V_READ, V_QUALITY, V_READ[:40], len(V_READ), V_START, "") == (
        V_READ[V_START:], V_QUALITY[V_START:])


def test_the_cut_finds_the_point_by_the_30_nt_after_it_on_another_target():
    # Two extra bases before the read MiXCR aligned.
    bases, quality = "TT" + V_READ, "!!" + V_QUALITY
    assert mr.cut_at_v(bases, quality, V_READ[:40], len(V_READ), V_START, V_KMER) == (
        V_READ[V_START:], V_QUALITY[V_START:])
    # Same length, another start.
    bases = "CA" + V_READ[2:]
    assert mr.cut_at_v(bases, V_QUALITY, V_READ[:40], len(V_READ), V_START, V_KMER) == (
        V_READ[V_START:], V_QUALITY[V_START:])


def test_a_read_without_a_usable_point_stays_whole():
    bases, quality = "TT" + V_READ, "!!" + V_QUALITY
    # No V alignment.
    assert mr.cut_at_v(V_READ, V_QUALITY, V_READ[:40], len(V_READ), None, "") == (V_READ, V_QUALITY)
    # The 30 nt are not in the read.
    assert mr.cut_at_v(bases, quality, V_READ[:40], len(V_READ), V_START, "A" * 30) == (
        bases, quality)
    # Fewer than 20 nt after the point to search for.
    assert mr.cut_at_v(bases, quality, V_READ[:40], len(V_READ), V_START, V_KMER[:19]) == (
        bases, quality)


def test_cluster_reads_start_at_the_v_gene_with_their_quality_in_step(tmp_path, monkeypatch):
    after_cut = write_read_set(tmp_path)
    run_reads_stage(tmp_path, monkeypatch)
    records = 0
    for path in sorted(tmp_path.glob("cl_*.fastq")):
        lines = path.read_text().splitlines()
        for i in range(0, len(lines), 4):
            _, file_id, n = lines[i][1:].split("|")
            assert (lines[i + 1], lines[i + 3]) == after_cut[(file_id, int(n))]
            records += 1
    assert records > 0


# --- Determinism --------------------------------------------------------------------


def test_the_same_set_twice_gives_identical_output(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    write_read_set(first)
    shutil.copytree(first, second)
    run_reads_stage(first, monkeypatch)
    run_reads_stage(second, monkeypatch)
    outputs = sorted(p.name for p in first.iterdir() if p.is_file())
    assert {"split.json", "reads.tsv", "report.json", "sequences.fasta"} <= set(outputs)
    assert any(name.startswith("cl_") for name in outputs)
    assert outputs == sorted(p.name for p in second.iterdir() if p.is_file())
    for name in outputs:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def test_the_grouping_does_not_depend_on_the_order_of_the_reads():
    # OTHER and its variant have 4 reads each: the tie goes by sequence.
    reads = ([BASE] * 10 + [substituted(BASE, 10)] * 3 + [OTHER] * 4
             + [substituted(BASE, 4, 10, 16)] * 2 + [substituted(OTHER, 9)] * 4)
    shuffled = list(reads)
    random.Random(3).shuffle(shuffled)
    expected = mr.cluster_cdr3s(reads, DISTANCE, GROUPING)
    assert mr.cluster_cdr3s(shuffled, DISTANCE, GROUPING) == expected
    assert mr.cluster_cdr3s(reads[::-1], DISTANCE, GROUPING) == expected


def test_kept_consensuses_do_not_depend_on_mitools_order(tmp_path):
    records = [("p00000_IGH_c001", "45", "GGGG"), ("p00000_IGH_c002", "45", "CCCC"),
               ("p00000_IGH_c002", "5", "TTTT"), ("p00000_IGK_c001", "20", "AAAA")]
    split = {"groups": {"p00000_IGH": {"pool": "p00000", "locus": "IGH", "counted": 100},
                        "p00000_IGK": {"pool": "p00000", "locus": "IGK", "counted": 20}},
             "clusters": {"p00000_IGH_c001": {"group": "p00000_IGH"},
                          "p00000_IGH_c002": {"group": "p00000_IGH"},
                          "p00000_IGK_c001": {"group": "p00000_IGK"}}}
    write_consensuses(tmp_path / "a.fastq", records)
    write_consensuses(tmp_path / "b.fastq", records[::-1])
    in_order = mr.read_consensuses(tmp_path / "a.fastq", split, 0.03)
    assert mr.read_consensuses(tmp_path / "b.fastq", split, 0.03) == in_order
    # Most reads first, ties by sequence.
    assert [c["bases"] for c in in_order[0]["p00000"]] == ["CCCC", "GGGG", "AAAA", "TTTT"]
