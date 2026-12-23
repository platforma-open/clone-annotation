"""The reads stage of the many-reads forms (nanopore): reads split by CDR3, one
consensus set per CDR3 cluster with mitool's consensus assembler.

Usage:
  many_reads.py pools <files_dir> <plan.json>
      Every read of every pool in one plain FASTQ, `reads.fastq`, for MiXCR. Each read
      is named `<pool>|<file>|<n>`.
  many_reads.py split <reads.fastq> <alignments.tsv> [options]
      The read set, its CDR3 clusters and the rescue of reads without a CDR3: one
      FASTQ per cluster, `cl_<cluster>.fastq`, for `mitool parse`, and `split.json`
      with the counts of every file, group and cluster.
  many_reads.py contract <consensus.fastq> <plan.json> <manifest.json> <split.json> [options]
      The reads-stage contract the shared tail reads, from the exported consensuses.
"""

import argparse
import collections
import csv
import json
import math
import pathlib
import re
import statistics
import sys

import edlib

from annotate import DECLARED_CLASS, LOCUS_CLASS, SIDES as CLASS_SIDES
from receptors import IG, RECEPTORS, declared_class
from read_fasta import COMPLEMENT, iter_fastq, mean_quality, open_text, six_frames

POOL_ID = "p%05d"
CLUSTER_FILE = "cl_%s.fastq"
VALID_CDR3 = frozenset("ACGTN")

# Why a read is not in the read set, or not counted in its group, in the words the
# Files table shows. A CDR3 group is a CDR3 cluster.
LOW_QUALITY = "Below the quality threshold"
NOT_ALIGNED = "Not aligned"
NO_V = "No V gene"
NO_J = "No J or C gene"
CHAINS_DIFFER = "V and J on different chains"
OTHER_RECEPTOR = "Chain of another receptor"
NO_STRAND = "Read direction unknown"
TIE = "Matched two CDR3 groups equally"
NO_MATCH = "Didn't match a CDR3 group"
SMALL_CLUSTER = "CDR3 group too small"
# Why a read counted in a cluster is in no kept consensus: its cluster was too small to
# assemble, mitool left it out, or its consensus fell under the share bar.
TOO_FEW = "Too few reads for a consensus"
LEFT_OUT = "Left out of the consensus"
UNDER_BAR = "Consensus under %s of the chain's reads"

# The plate a read row names when its file name carries none, as the Sanger rows do.
NO_PLATE = "No plate"

# Which side a locus belongs to: kappa and lambda compete for one light call.
SIDES = {locus: CLASS_SIDES[chain_class] for locus, chain_class in LOCUS_CLASS.items()}


def write_pools(files_dir, plan_path):
    """Writes every pool's reads, file by file, as one plain FASTQ. Pools stay
    contiguous, so `split` holds one pool at a time."""
    files = pathlib.Path(files_dir)
    plan = json.loads(pathlib.Path(plan_path).read_text())
    with open("reads.fastq", "w") as out:
        for index, pool in enumerate(plan):
            pool_id = POOL_ID % index
            for file_id in pool.get("files", []):
                with open_text(files / file_id) as handle:
                    for n, (_, bases, quality) in enumerate(iter_fastq(handle)):
                        out.write("@%s|%s|%d\n%s\n+\n%s\n" % (pool_id, file_id, n, bases, quality))
    return 0


def read_fastq(path):
    """Yields (name, bases, quality) of a plain FASTQ."""
    with open(path) as handle:
        yield from iter_fastq(handle)


# Gene-name prefixes that differ from the gene's locus in MiXCR's library: salmon's IGSV,
# IGSJ and IGSC genes are lambda (IGL).
LOCUS_OF_PREFIX = {"IGS": "IGL"}


def locus(hit):
    """`IGHV3-23*00` → `IGH`; `IGSC1*00` → `IGL`."""
    prefix = hit[:3].upper() if len(hit) >= 4 else ""
    return LOCUS_OF_PREFIX.get(prefix, prefix)


ALIGNMENT_COLUMNS = ("readId", "bestVHit", "bestJHit", "bestCHit", "nSeqCDR3",
                     "targetSequences", "bestVAlignment")


def require_columns(header, needed, what):
    """Stops with one line naming the columns of `needed` that MiXCR's `what` table
    lacks, and the header it has: a renamed column would otherwise read as empty."""
    missing = [name for name in needed if name not in header]
    if missing:
        sys.exit("MiXCR's %s table lacks %s; its header: %s"
                 % (what, ", ".join(missing), " ".join(header)))


ALPHA_DELTA = ("TRA", "TRD")


def chain_locus(v, partner):
    """The locus of a read's V and its J (or C), or "" when they are of two chains.
    Alpha and delta chains share V genes, so the J tells which of the two it is."""
    if v == partner or (v in ALPHA_DELTA and partner in ALPHA_DELTA):
        return partner
    return ""


def read_alignments(path, receptor=IG):
    """MiXCR's per-read table, by read index: the read's locus (or why it has none, as
    for a chain of another receptor than the run's),
    its CDR3, the start and length of the target MiXCR aligned (the read or its
    reverse complement), and where its V alignment starts on that target with the
    30 nt from there (None and "" without one). Columns are read by header name; a
    header without one of ALIGNMENT_COLUMNS stops the run."""
    out = {}
    with open(path, newline="") as handle:
        rows = csv.reader(handle, delimiter="\t")
        header = next(rows, None)
        if header is None:
            return out
        require_columns(header, ALIGNMENT_COLUMNS, "alignment")
        at = {name: header.index(name) for name in ALIGNMENT_COLUMNS}

        for row in rows:
            if not row:
                continue

            def get(name):
                i = at[name]
                return row[i].strip() if i < len(row) else ""

            # V and J on one locus; C stands in for a J MiXCR did not find.
            v = locus(get("bestVHit"))
            partner = locus(get("bestJHit")) or locus(get("bestCHit"))
            if not v:
                found, reason = "", NO_V
            elif not partner:
                found, reason = "", NO_J
            else:
                found, reason = chain_locus(v, partner), ""
                if not found:
                    reason = CHAINS_DIFFER
                elif found not in RECEPTORS[receptor].loci:
                    found, reason = "", OTHER_RECEPTOR
            target = get("targetSequences").split(",")[0].upper()
            # MiXCR writes an alignment as refFrom|refTo|refLength|seqFrom|seqTo|...
            fields = get("bestVAlignment").split(",")[0].split("|")
            v_start = int(fields[3]) if len(fields) > 3 and fields[3].isdigit() else None
            if v_start is not None and v_start >= len(target):
                v_start = None
            v_kmer = target[v_start:v_start + 30] if v_start is not None else ""
            out[int(get("readId"))] = (found, reason, get("nSeqCDR3").upper(),
                                       target[:40], len(target), v_start, v_kmer)
    return out


def orient(bases, quality, cdr3, target_start, target_length):
    """The read in the orientation of its V(D)J: as read, or reverse complemented.
    Where its CDR3 lies decides; without a CDR3, which strand MiXCR's target matches."""
    reverse = bases.translate(COMPLEMENT)[::-1]
    if cdr3:
        if cdr3 in bases:
            return bases, quality
        if cdr3 in reverse:
            return reverse, quality[::-1]
    if target_start:
        if target_length == len(bases) and bases.startswith(target_start):
            return bases, quality
        if target_length == len(bases) and reverse.startswith(target_start):
            return reverse, quality[::-1]
        if target_start in bases:
            return bases, quality
        if target_start in reverse:
            return reverse, quality[::-1]
    return None


def cut_at_v(bases, quality, target_start, target_length, v_start, v_kmer):
    """The oriented read from where MiXCR's V alignment starts. What comes before (an
    adapter, the untranslated start of the transcript, a leader MiXCR didn't align) is
    dropped, so reads starting at different points don't pile up in the consensus.
    The point is MiXCR's own when its target is the oriented read, else found by the
    30 nt that follow it; a read where neither works stays whole."""
    if v_start is None:
        return bases, quality
    if target_length == len(bases) and bases.startswith(target_start):
        cut = v_start
    elif len(v_kmer) >= 20 and v_kmer in bases:
        cut = bases.index(v_kmer)
    else:
        return bases, quality
    return bases[cut:], quality[cut:]


def is_valid_cdr3(cdr3):
    return len(cdr3) >= 15 and set(cdr3) <= VALID_CDR3


class Distance:
    """How far a CDR3 may be from its cluster's centre: `max(floor, ceil(share ×
    centre length))` edits."""

    def __init__(self, floor, share):
        self.floor, self.share = floor, share

    def limit(self, centre):
        return max(self.floor, math.ceil(self.share * len(centre) - 1e-9))


class Grouping:
    """How CDR3s join a cluster. A CDR3 joins the closest centre (fewest edits; the
    earlier between equals) within the distance that passes the count test or the
    homopolymer exception. The count test is mitool refine-tags' (`TagCorrector`): the joining
    CDR3's reads must fit read errors of the centre, lambda = centre reads x the product
    over the edits of (error + background), joined when P(Poisson(lambda) <= reads) <
    1 - power. `fold_under`: before the rescue, a cluster with fewer reads with a CDR3
    joins the nearest larger one within the distance (0 = off)."""

    def __init__(self, quality=7, background_substitution=1e-3, background_indel=1e-5,
                 power=1e-3, homopolymer_min=4, fold_under=3):
        self.error = 10 ** (-quality / 10)
        self.background_substitution = background_substitution
        self.background_indel = background_indel
        self.power = power
        self.homopolymer_min = homopolymer_min
        self.fold_under = fold_under


def poisson_cdf(n, lam):
    """P(Poisson(lam) <= n), in logs so large counts do not overflow."""
    if lam <= 0:
        return 1.0
    sd = math.sqrt(lam)
    if n > lam + 12 * sd + 15:
        return 1.0
    if n < lam - 12 * sd - 15:
        return 0.0
    log_lam = math.log(lam)
    terms = [-lam + k * log_lam - math.lgamma(k + 1) for k in range(n + 1)]
    top = max(terms)
    return min(1.0, math.exp(top) * sum(math.exp(t - top) for t in terms))


def edits_within(a, b, limit):
    """The edits turning `a` into `b`, or -1 when above `limit`."""
    if abs(len(a) - len(b)) > limit:
        return -1
    return edlib.align(a, b, mode="NW", task="distance", k=limit)["editDistance"]


def edit_kinds(a, b):
    """The edits of one shortest alignment of `a` onto `b`: (substitutions,
    insertions and deletions)."""
    cigar = edlib.align(a, b, mode="NW", task="path")["cigar"] or ""
    substitutions = indels = 0
    for count, op in re.findall(r"(\d+)([=XID])", cigar):
        if op == "X":
            substitutions += int(count)
        elif op != "=":
            indels += int(count)
    return substitutions, indels


def infix_edits(pattern, text, limit):
    """The fewest edits turning `pattern` into some substring of `text` (the text's
    ends are free), or -1 when above `limit`."""
    return edlib.align(pattern, text, mode="HW", task="distance", k=limit)["editDistance"]


def runs(s):
    """`AAACG` -> [("A", 3), ("C", 1), ("G", 1)]."""
    return [(m.group(0)[0], len(m.group(0)))
            for m in re.finditer(r"A+|C+|G+|T+|N+|[^ACGTN]+", s)]


def homopolymer_only(cdr3, centre, homopolymer_min):
    """Whether every difference is a length change of a homopolymer run of at least
    `homopolymer_min` bases in the centre: the same runs in the same order, every run
    whose length differs is that long in the centre, and the length changes account
    for every edit. A base moved from one run to its neighbour is a substitution: it
    changes two runs by one each but is one edit, so it doesn't pass."""
    a, b = runs(cdr3), runs(centre)
    if len(a) != len(b):
        return False
    if not all(base_a == base_b and (len_a == len_b or len_b >= homopolymer_min)
               for (base_a, len_a), (base_b, len_b) in zip(a, b)):
        return False
    change = sum(abs(len_a - len_b) for (_, len_a), (_, len_b) in zip(a, b))
    return change == edlib.align(cdr3, centre, task="distance")["editDistance"]


def cluster_cdr3s(cdr3s, distance, grouping):
    """Distinct CDR3s, most reads first (ties by sequence), each join the closest centre
    (fewest edits, within the centre's distance) that the grouping accepts, else start a
    new cluster; between equally close centres, the earlier one. Then, if on, the fold.
    Returns the centres in creation order (None for a cluster folded away) and each
    CDR3's cluster index."""
    counts = collections.Counter(cdr3s)
    centres, member_of = [], {}

    def accepts(cdr3, centre):
        if homopolymer_only(cdr3, centre, grouping.homopolymer_min):
            return True
        substitutions, indels = edit_kinds(cdr3, centre)
        lam = (counts[centre]
               * (grouping.error + grouping.background_substitution) ** substitutions
               * (grouping.error + grouping.background_indel) ** indels)
        return poisson_cdf(counts[cdr3], lam) < 1 - grouping.power

    for cdr3 in sorted(counts, key=lambda s: (-counts[s], s)):
        best = None
        for index, centre in enumerate(centres):
            edits = edits_within(cdr3, centre, distance.limit(centre))
            if edits < 0 or (best is not None and edits >= best[0]):
                continue
            if accepts(cdr3, centre):
                best = (edits, index)
        if best is not None:
            member_of[cdr3] = best[1]
        else:
            member_of[cdr3] = len(centres)
            centres.append(cdr3)

    if grouping.fold_under > 0:
        # Sizes before any fold: each small cluster joins the nearest large one within
        # the large one's distance (fewest edits; ties to the larger, then the earlier).
        size = collections.Counter()
        for cdr3, index in member_of.items():
            size[index] += counts[cdr3]
        large = [i for i in range(len(centres)) if size[i] >= grouping.fold_under]
        into = {}
        for small in range(len(centres)):
            if size[small] >= grouping.fold_under:
                continue
            candidates = []
            for target in large:
                limit = distance.limit(centres[target])
                edits = edits_within(centres[small], centres[target], limit)
                if edits >= 0:
                    candidates.append((edits, -size[target], target))
            if candidates:
                into[small] = min(candidates)[2]
        for cdr3, index in member_of.items():
            member_of[cdr3] = into.get(index, index)
        centres = [None if i in into else centre for i, centre in enumerate(centres)]
    return centres, member_of


def rescue(bases, centres, distance, support=None, tie_min_reads=0):
    """The cluster a read without a CDR3 joins: the centre found in the read with the
    fewest edits, within that centre's distance. Returns (index, None), or (None,
    reason) when none is close enough or two centres tie for fewest. In a tie, a
    cluster with fewer than `tie_min_reads` reads with a CDR3 (`support`) doesn't count
    (0 = off): if exactly one tied cluster is left, the read joins it. An empty centre (a folded cluster) takes no reads."""

    def settle(tied):
        if len(tied) == 1:
            return tied[0], None
        if tie_min_reads > 0:
            kept = [i for i in tied if support[i] >= tie_min_reads]
            if len(kept) == 1:
                return kept[0], None
        return None, TIE

    exact = [i for i, centre in enumerate(centres) if centre and centre in bases]
    if exact:
        return settle(exact)
    best, best_at = None, []
    for index, centre in enumerate(centres):
        if not centre:
            continue
        edits = infix_edits(centre, bases, distance.limit(centre))
        if edits < 0:
            continue
        if best is None or edits < best:
            best, best_at = edits, [index]
        elif edits == best:
            best_at.append(index)
    if not best_at:
        return None, NO_MATCH
    return settle(best_at)


def split_group(group_id, reads, distance, dissolve_under, grouping, tie_min_reads=0):
    """Splits one group (pool × locus) into clusters. `reads` are (name, bases,
    quality, cdr3), bases oriented. Returns the clusters as (id, centre, reads), each
    left-out read's name with its reason, and whether the group stayed whole."""
    with_cdr3 = [r for r in reads if is_valid_cdr3(r[3])]
    if not with_cdr3:
        # No CDR3 to split by: the group's reads make one consensus set.
        return [(group_id + "_all", "", list(reads))], {}, True

    centres, member_of = cluster_cdr3s([r[3] for r in with_cdr3], distance, grouping)
    members = [[] for _ in centres]
    for r in with_cdr3:
        members[member_of[r[3]]].append(r)

    # The rescue, against the centres left after the fold; ties are settled by each
    # cluster's reads with a CDR3, counted before the rescue.
    support = [len(cluster) for cluster in members]
    left_out = {}
    for r in reads:
        if is_valid_cdr3(r[3]):
            continue
        index, reason = rescue(r[1], centres, distance, support, tie_min_reads)
        if index is None:
            left_out[r[0]] = reason
        else:
            members[index].append(r)

    # After the rescue, a cluster with fewer reads than `dissolve_under` is dissolved
    # and its reads left out. If none is left, the group
    # stays whole.
    if dissolve_under > 0:
        small = [i for i, cluster in enumerate(members) if cluster and len(cluster) < dissolve_under]
        if len(small) == sum(1 for cluster in members if cluster):
            return [(group_id + "_all", "", list(reads))], {}, True
        for i in small:
            left_out.update((r[0], SMALL_CLUSTER) for r in members[i])
            members[i] = []

    clusters = [("%s_c%03d" % (group_id, i + 1), centres[i], cluster)
                for i, cluster in enumerate(members) if cluster]
    return clusters, left_out, False


# Each quality character's error probability, for a read's quality as basecallers
# compute it: the mean error probability over the read, back on the Phred scale.
ERROR_PROBABILITY = {chr(33 + q): 10 ** (-q / 10) for q in range(94)}


def read_qscore(quality):
    """A read's mean quality, averaged as error probabilities (the basecaller's
    pass / fail measure), to one decimal: the value shown and the one filtered on."""
    if not quality:
        return 0.0
    counts = collections.Counter(quality)
    error = sum(ERROR_PROBABILITY.get(c, 1.0) * n for c, n in counts.items()) / len(quality)
    return round(-10 * math.log10(error), 1)


def write_split(reads_path, alignments_path, distance, dissolve_under, min_reads, plan_path=None,
                grouping=None, tie_min_reads=0, min_read_quality=0, cut_v=False,
                receptor=IG):
    grouping = grouping or Grouping()
    alignments = read_alignments(alignments_path, receptor)
    # Read Quality: one row per read, every read before any is dropped, with the plate
    # and well its pool belongs to.
    plan = json.loads(pathlib.Path(plan_path).read_text()) if plan_path else []
    read_rows = open("reads.tsv", "w")
    read_rows.write("readKey\tplate\twell\tmeanQuality\tusableLength\n")
    files = collections.defaultdict(
        lambda: {"reads": 0, "counted": 0, "dropped": collections.Counter(), "chains": set()})
    # The mean quality of the reads each file contributed to a consensus.
    used_qualities = collections.defaultdict(list)
    groups, clusters, pools = {}, {}, {}

    def file_of(name):
        return name.split("|")[1]

    def finish_pool(pool_id, by_locus):
        for locus_name in sorted(by_locus):
            group_id = "%s_%s" % (pool_id, locus_name)
            reads = by_locus[locus_name]
            made, left_out, whole = split_group(group_id, reads, distance, dissolve_under, grouping,
                                                tie_min_reads)
            used = [read_qscore(r[2]) for c in made for r in c[2]]
            groups[group_id] = {
                "pool": pool_id,
                "locus": locus_name,
                "readSet": len(reads),
                # Sum of the used reads' mean qualities, so sides can be averaged over groups.
                "usedQualitySum": round(sum(used), 1),
                # The reads a consensus share counts: in a cluster (with a CDR3 or
                # rescued), or every read of a group that stayed whole.
                "counted": sum(len(c[2]) for c in made),
                "whole": whole,
                "leftOut": dict(collections.Counter(left_out.values())),
            }
            for cluster_id, centre, members in made:
                # Each file's reads in the cluster, so the contract can tell which files
                # the reads no kept consensus uses came from.
                clusters[cluster_id] = {
                    "group": group_id, "reads": len(members), "cdr3": centre,
                    "files": dict(collections.Counter(file_of(r[0]) for r in members)),
                    "assembled": len(members) >= min_reads}
                for r in members:
                    files[file_of(r[0])]["counted"] += 1
                    used_qualities[file_of(r[0])].append(read_qscore(r[2]))
                # A consensus needs at least `min_reads` reads (KCA's
                # minRecordsPerConsensus), so a smaller cluster is counted, not assembled.
                if len(members) < min_reads:
                    continue
                with open(CLUSTER_FILE % cluster_id, "w") as out:
                    for name, bases, quality, _ in sorted(members):
                        out.write("@%s\n%s\n+\n%s\n" % (name, bases, quality))
            for name, reason in left_out.items():
                files[file_of(name)]["dropped"][reason] += 1

    def pool_stats(qualities, lengths, keep_counts=False):
        # Every read of the pool, before any is dropped: how the sequencing went. A
        # pool also keeps its quality sum and length counts, so plates can be summed.
        stats = {"reads": len(lengths),
                 "meanQuality": round(statistics.fmean(qualities), 1) if qualities else None,
                 "medianLength": int(statistics.median(lengths)) if lengths else None}
        if keep_counts:
            stats["qualitySum"] = round(sum(qualities), 1)
            stats["lengthCounts"] = dict(collections.Counter(lengths))
        return stats

    current, by_locus = None, collections.defaultdict(list)
    qualities, lengths = [], []
    file_qualities, file_lengths = collections.defaultdict(list), collections.defaultdict(list)
    for index, (name, bases, quality) in enumerate(read_fastq(reads_path)):
        pool_id, file_id = name.split("|")[:2]
        if pool_id != current:
            if current is not None:
                finish_pool(current, by_locus)
                pools[current] = pool_stats(qualities, lengths, keep_counts=True)
            current, by_locus = pool_id, collections.defaultdict(list)
            qualities, lengths = [], []
        files[file_id]["reads"] += 1
        qualities.append(read_qscore(quality))
        lengths.append(len(bases))
        pool = plan[int(pool_id[1:])] if plan else {}
        read_rows.write("%s\t%s\t%s\t%s\t%d\n" % (name, pool.get("plate") or NO_PLATE,
                                                 pool.get("well", ""), qualities[-1], len(bases)))
        file_qualities[file_id].append(qualities[-1])
        file_lengths[file_id].append(len(bases))
        if min_read_quality and qualities[-1] < min_read_quality:
            files[file_id]["dropped"][LOW_QUALITY] += 1
            continue
        found = alignments.get(index)
        if found is None:
            files[file_id]["dropped"][NOT_ALIGNED] += 1
            continue
        locus_name, reason, cdr3, target_start, target_length, v_start, v_kmer = found
        if not locus_name:
            files[file_id]["dropped"][reason] += 1
            continue
        oriented = orient(bases.upper(), quality, cdr3, target_start, target_length)
        if oriented is None:
            files[file_id]["dropped"][NO_STRAND] += 1
            continue
        if cut_v:
            oriented = cut_at_v(*oriented, target_start, target_length, v_start, v_kmer)
        files[file_id]["chains"].add(locus_name)
        by_locus[locus_name].append((name, oriented[0], oriented[1], cdr3))
    if current is not None:
        finish_pool(current, by_locus)
        pools[current] = pool_stats(qualities, lengths, keep_counts=True)
    read_rows.close()

    pathlib.Path("split.json").write_text(json.dumps({
        "files": {f: dict(v, dropped=dict(v["dropped"]), chains=sorted(v["chains"]),
                          **{k: x for k, x in pool_stats(file_qualities[f], file_lengths[f]).items()
                             if k != "reads"},
                          usedMeanQuality=round(statistics.fmean(used_qualities[f]), 1)
                          if used_qualities[f] else None)
                  for f, v in files.items()},
        "pools": pools,
        "groups": groups,
        "clusters": clusters,
        "receptor": receptor,
    }, indent=1, sort_keys=True))
    return 0


def read_consensuses(path, split, min_share):
    """The exported consensuses by pool, and each cluster's reads in a consensus and in
    a kept one, as (by_pool, {cluster: {"built", "kept"}}). A header reads `@<index>
    W=<reads> CELL|<cluster>`: W is the number of reads the consensus was built from. A
    consensus is kept when W reaches `min_share` of its side's counted reads in the pool
    (heavy, or kappa and lambda together). Sorted by reads, then by sequence, so the
    result does not depend on mitool's order."""
    by_pool = {}
    support = collections.defaultdict(lambda: {"built": 0, "kept": 0})
    if path is None or not pathlib.Path(path).exists():
        return by_pool, support
    side_counted = collections.Counter()
    for group in split["groups"].values():
        side_counted[(group["pool"], SIDES.get(group["locus"]))] += group["counted"]
    lines = pathlib.Path(path).read_text().splitlines()
    for i in range(0, len(lines) - 3, 4):
        fields = lines[i][1:].split()
        weight = next(f[2:] for f in fields if f.startswith("W="))
        cluster = next(f.split("|", 1)[1] for f in fields if f.startswith("CELL|"))
        group = split["groups"][split["clusters"][cluster]["group"]]
        reads = int(float(weight))
        support[cluster]["built"] += reads
        if reads < min_share * side_counted[(group["pool"], SIDES.get(group["locus"]))]:
            continue
        support[cluster]["kept"] += reads
        by_pool.setdefault(group["pool"], []).append({
            "bases": lines[i + 1].strip().upper(),
            "quality": lines[i + 3].strip(),
            "readSupport": reads,
            "locus": group["locus"],
        })
    for consensuses in by_pool.values():
        consensuses.sort(key=lambda c: (-c["readSupport"], c["bases"]))
    return by_pool, support


def share_out(total, capacity):
    """`total` reads split over files in proportion to `capacity` ({file: reads}), as
    whole reads that add up to `total`, largest remainders first (ties by file)."""
    whole = sum(capacity.values())
    if not total or not whole:
        return {}
    exact = {f: total * n / whole for f, n in capacity.items()}
    out = {f: int(x) for f, x in exact.items()}
    for f in sorted(exact, key=lambda f: (out[f] - exact[f], f))[:total - sum(out.values())]:
        out[f] += 1
    return out


def unused_reads(split, support, min_share):
    """Reads counted in a cluster that no kept consensus uses, by file and why, as
    {file: Counter}. mitool doesn't say which reads it left out, so a cluster pooled from
    several files shares them out in proportion to each file's reads in it."""
    under = UNDER_BAR % ("%g %%" % (100 * min_share))
    unused = collections.defaultdict(collections.Counter)
    for cluster_id, cluster in sorted(split["clusters"].items()):
        made = support.get(cluster_id, {"built": 0, "kept": 0})
        if not cluster.get("assembled", True):
            reasons = [(TOO_FEW, cluster["reads"])]
        else:
            reasons = [(LEFT_OUT, cluster["reads"] - made["built"]),
                       (under, made["built"] - made["kept"])]
        left = dict(cluster.get("files", {}))
        for reason, count in reasons:
            for file_id, n in share_out(max(0, min(count, sum(left.values()))), left).items():
                if n:
                    unused[file_id][reason] += n
                    left[file_id] -= n
    return unused


def read_stats(pools):
    """Total reads, mean read quality and median read length over a set of pools,
    from their quality sums and length counts."""
    reads = sum(p.get("reads", 0) for p in pools)
    if reads == 0:
        return {"totalReads": 0, "meanReadQuality": None, "medianReadLength": None}
    counts = collections.Counter()
    for p in pools:
        counts.update({int(k): v for k, v in p.get("lengthCounts", {}).items()})
    return {"totalReads": reads,
            "meanReadQuality": round(sum(p.get("qualitySum", 0) for p in pools) / reads, 1),
            # The same rule as a pool's and a file's median.
            "medianReadLength": int(statistics.median(counts.elements()))}


# The one-letter tag that keeps a well's heavy and light sequences apart when the file
# names give no chain: both share the well's plate, well and (empty) declared chain.
SIDE_TAGS = {"heavy": "H", "light": "L"}


def largest_side(consensuses, side_reads):
    """Of the sides with a consensus, the one with the most counted reads (heavy on a
    tie)."""
    found = sorted({SIDES.get(c["locus"]) for c in consensuses} - {None})
    return max(found, key=lambda s: side_reads.get(s, 0)) if found else None


def sides_to_call(consensuses, side_reads, min_side_reads, min_side_share):
    """The sides of a pool without a declared chain that get a sequence: every side
    whose counted reads reach `min_side_reads` and `min_side_share` of the pool's, so a
    few stray reads of the other chain do not make a second sequence; if none does,
    the side of the largest consensus."""
    top_side = SIDES.get(consensuses[0]["locus"])
    found = {SIDES.get(c["locus"]) for c in consensuses}
    total = sum(side_reads.values())
    sides = [side for side in ("heavy", "light") if side in found
             and side_reads.get(side, 0) >= min_side_reads
             and side_reads.get(side, 0) >= min_side_share * total]
    return sides or [top_side]


def holds_other_receptor(files):
    """Whether a pool's reads are mostly chains of another receptor than the run's: more
    of them were dropped for that than for any other reason, or counted."""
    fates = collections.Counter()
    for counts in files:
        fates.update(counts.get("dropped", {}))
        fates["counted"] += counts.get("counted", 0)
    other = fates.pop(OTHER_RECEPTOR, 0)
    return other > max(fates.values(), default=0)


def declared_sides(plan, by_pool, side_reads, receptor=IG):
    """The side each pool of a declared chain gets, as {index: (side, note)}. A pool
    gets its named chain whenever it holds a consensus of it, noted "minority" when the
    other chain has more counted reads; without one, its largest side, noted "absent".
    A swap, where each of a clone's two named files is mostly the chain the other is
    named for, gets its largest sides, noted "swap". A name this can't read gets the
    largest side."""
    named, largest = {}, {}
    by_clone = collections.defaultdict(list)
    for index, pool in enumerate(plan):
        consensuses = by_pool.get(POOL_ID % index, [])
        if not pool.get("chain") or not consensuses:
            continue
        named[index] = CLASS_SIDES.get(declared_class(pool["chain"], DECLARED_CLASS, receptor))
        largest[index] = largest_side(consensuses, side_reads.get(POOL_ID % index, {}))
        if pool.get("pairKey"):
            by_clone[pool["pairKey"]].append(index)
    swapped = set()
    for members in by_clone.values():
        if len(members) != 2:
            continue
        a, b = members
        if (named[a] and named[b] and named[a] != named[b]
                and largest[a] == named[b] and largest[b] == named[a]):
            swapped.update(members)
    chosen = {}
    for index, side in named.items():
        reads = side_reads.get(POOL_ID % index, {})
        found = {SIDES.get(c["locus"]) for c in by_pool[POOL_ID % index]}
        if index in swapped:
            chosen[index] = (largest[index], "swap")
        elif not side:
            chosen[index] = (largest[index], "")
        elif side in found:
            other = max((n for s, n in reads.items() if s != side), default=0)
            chosen[index] = (side, "minority" if reads.get(side, 0) < other else "")
        else:
            chosen[index] = (largest[index], "absent")
    return chosen


def write_contract(consensus_path, plan_path, manifest_path, split_path, min_share,
                   min_side_reads, min_side_share):
    """One sequence per pool and side, with every kept consensus it lists as a
    candidate; the calling stage (annotate.py) picks the side's sequence among them. A
    pool of a declared chain has one side; without a declared chain a well can have a
    heavy and a light sequence, told apart by their side tag. A side lists its own
    consensuses and those of any side of the pool that gets no sequence, so every
    consensus is listed once. Each candidate is its own record in sequences.fasta and
    frames.fasta, and the side's counted reads are the share's denominator."""
    plan = json.loads(pathlib.Path(plan_path).read_text())
    manifest = json.loads(pathlib.Path(manifest_path).read_text())
    split = json.loads(pathlib.Path(split_path).read_text())
    by_pool, support = read_consensuses(consensus_path, split, min_share)
    unused = unused_reads(split, support, min_share)

    side_reads = collections.defaultdict(collections.Counter)
    side_quality = collections.defaultdict(collections.Counter)
    for group in split["groups"].values():
        side = SIDES.get(group["locus"])
        if side:
            side_reads[group["pool"]][side] += group["counted"]
            side_quality[group["pool"]][side] += group.get("usedQualitySum", 0)

    chosen = declared_sides(plan, by_pool, side_reads, split.get("receptor", IG))
    sequences, set_aside, reads, nucleotides, frames = [], [], [], [], []
    for index, pool in enumerate(plan):
        seq_id = "s%05d" % index
        pool_id = POOL_ID % index
        consensuses = by_pool.get(pool_id, [])
        paths = [manifest[f]["path"] for f in pool.get("files", [])]
        stats = split.get("pools", {}).get(pool_id, {})
        base = {
            "id": seq_id,
            "plate": pool.get("plate", ""),
            "well": pool.get("well", ""),
            "chain": pool.get("chain", ""),
            "pairKey": pool.get("pairKey", ""),
            "sideReads": dict(side_reads.get(pool_id, {})),
            "filesMerged": len(paths),
            "totalReads": stats.get("reads"),
        }
        other_receptor = not consensuses and holds_other_receptor(
            [split["files"].get(f, {}) for f in pool.get("files", [])])
        no_sequence = "Other receptor" if other_receptor else "No consensus"
        for file_id in pool.get("files", []):
            # Reads in the file, reads in a kept consensus, and every other read by why
            # it is not, for the Files table.
            counts = split["files"].get(file_id, {})
            lost = unused.get(file_id, collections.Counter())
            row = {"id": file_id, "path": manifest[file_id]["path"],
                   "plate": manifest[file_id]["plate"],
                   "reads": counts.get("reads", 0),
                   "counted": counts.get("counted", 0) - sum(lost.values()),
                   "dropped": dict(collections.Counter(counts.get("dropped", {})) + lost),
                   "chains": counts.get("chains", []),
                   "meanQuality": counts.get("meanQuality"),
                   "usedMeanQuality": counts.get("usedMeanQuality"),
                   "medianLength": counts.get("medianLength")}
            reads.append(dict(row, kept=bool(consensuses)))
            if not consensuses:
                set_aside.append({"path": row["path"], "plate": row["plate"],
                                  "reason": no_sequence})
        if not consensuses:
            sequences.append(dict(base, source="none", reads=[], reason=no_sequence,
                                  **({"otherReceptor": True} if other_receptor else {})))
            continue
        pool_sides = side_reads.get(pool_id, {})
        note = ""
        if pool.get("chain"):
            side, note = chosen[index]
            called = [side]
        else:
            called = sides_to_call(consensuses, pool_sides, min_side_reads, min_side_share)
        for side in called:
            listed = [c for c in consensuses
                      if SIDES.get(c["locus"]) == side or SIDES.get(c["locus"]) not in called]
            # A second side of the same well gets its own id and side tag.
            entry_id = seq_id if len(called) == 1 else "%s.%s" % (seq_id, SIDE_TAGS[side].lower())
            side_total = pool_sides.get(side, 0)
            # The mean quality of the reads used on the sequence's side of the well.
            used_quality = (round(side_quality[pool_id][side] / side_total, 1)
                            if side_total else None)
            candidates = []
            for k, c in enumerate(listed):
                candidate_id = "%s.c%d" % (entry_id, k + 1)
                bases = c["bases"]
                candidates.append({"id": candidate_id, "readSupport": c["readSupport"],
                                   "locus": c["locus"], "side": SIDES.get(c["locus"]),
                                   "length": len(bases), "meanQuality": mean_quality(c["quality"])})
                nucleotides.append(">%s\n%s\n" % (candidate_id, bases))
                frames.extend(six_frames(candidate_id, bases))
            entry = dict(base, id=entry_id, source="consensus", reads=paths, qualityScale="read",
                         side=side, sideCounted=side_total, usedMeanQuality=used_quality,
                         candidates=candidates)
            if len(called) > 1:
                entry["sideTag"] = SIDE_TAGS[side]
            if note == "minority":
                entry["namedMinority"] = True
            elif note == "absent":
                entry["namedAbsent"] = True
            sequences.append(entry)

    pathlib.Path("sequences.fasta").write_text("".join(nucleotides))
    pathlib.Path("frames.fasta").write_text("".join(frames))
    # Read quality per well (the Plate Map), per plate and for the whole set (QC
    # Metrics). A well's pools (one per declared chain) count together.
    pool_plates = collections.defaultdict(list)
    pool_wells = collections.defaultdict(lambda: collections.defaultdict(list))
    for index, pool in enumerate(plan):
        stats = split.get("pools", {}).get(POOL_ID % index)
        if stats:
            pool_plates[pool.get("plate", "")].append(stats)
            pool_wells[pool.get("plate", "")][pool.get("well", "")].append(stats)
    all_pools = [s for pools in pool_plates.values() for s in pools]
    pathlib.Path("report.json").write_text(json.dumps({
        "reads": sorted(reads, key=lambda r: r["path"]),
        "setAside": sorted(set_aside, key=lambda s: s["path"]),
        "sequences": sequences,
        "readStats": {
            "wells": {plate: {well: read_stats(pools) for well, pools in sorted(wells.items())}
                      for plate, wells in sorted(pool_wells.items())},
            "plates": {plate: read_stats(pools) for plate, pools in sorted(pool_plates.items())},
            "total": read_stats(all_pools),
        },
    }, indent=2))
    pathlib.Path("peaks.json").write_text("{}")
    # Read Quality's rows (one per read) come from split, which sees every read.
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    pools = commands.add_parser("pools")
    pools.add_argument("files_dir")
    pools.add_argument("plan")

    split = commands.add_parser("split")
    split.add_argument("reads")
    split.add_argument("alignments")
    split.add_argument("--distance-floor", type=int, default=3,
                       help="the fewest edits a CDR3 may differ from its cluster's centre")
    split.add_argument("--distance-share", type=float, default=0.15,
                       help="the edits allowed per base of the centre, when above the floor")
    split.add_argument("--dissolve-under", type=int, default=3,
                       help="after the rescue, dissolve clusters with fewer reads (0 = off)")
    split.add_argument("--count-test-quality", type=float, default=7,
                       help="the Phred quality behind each edit's error rate in the count test")
    split.add_argument("--background-substitution", type=float, default=1e-3)
    split.add_argument("--background-indel", type=float, default=1e-5)
    split.add_argument("--count-test-power", type=float, default=1e-3)
    split.add_argument("--homopolymer-min", type=int, default=4,
                       help="the shortest run in the centre whose length change still joins")
    split.add_argument("--fold-under", type=int, default=3,
                       help="before the rescue, fold clusters with fewer reads with a CDR3 "
                            "into the nearest larger one (0 = off)")
    split.add_argument("--min-reads", type=int, default=3,
                       help="the fewest reads a cluster needs to be assembled")
    split.add_argument("--min-read-quality", type=float, default=10,
                       help="drop reads whose mean quality, averaged as error probabilities, is "
                            "under this (0 = off)")
    split.add_argument("--tie-min-reads", type=int, default=3,
                       help="in a rescue tie, the fewest reads with a CDR3 a cluster needs to "
                            "count (0 = off)")
    split.add_argument("--cut-at-v", action="store_true",
                       help="cut each read where its V alignment starts, before the grouping")
    split.add_argument("--receptor", choices=sorted(RECEPTORS), default=IG,
                       help="drop reads of any other receptor's chains")
    split.add_argument("--plan", help="the pool plan, for each read's plate and well in reads.tsv")

    contract = commands.add_parser("contract")
    contract.add_argument("consensus")
    contract.add_argument("plan")
    contract.add_argument("manifest")
    contract.add_argument("split")
    contract.add_argument("--min-share", type=float, default=0.03,
                          help="the fewest reads a consensus needs, as a share of its side's "
                               "counted reads in the pool (kappa and lambda together)")
    contract.add_argument("--min-side-reads", type=int, default=10,
                          help="without a declared chain, the fewest counted reads a side "
                               "needs to get its own sequence")
    contract.add_argument("--min-side-share", type=float, default=0.1,
                          help="without a declared chain, the share of the well's counted "
                               "reads a side needs to get its own sequence")

    args = parser.parse_args(argv[1:])
    if args.command == "pools":
        return write_pools(args.files_dir, args.plan)
    if args.command == "split":
        grouping = Grouping(quality=args.count_test_quality,
                            background_substitution=args.background_substitution,
                            background_indel=args.background_indel, power=args.count_test_power,
                            homopolymer_min=args.homopolymer_min, fold_under=args.fold_under)
        return write_split(args.reads, args.alignments,
                           Distance(args.distance_floor, args.distance_share),
                           args.dissolve_under, args.min_reads, args.plan, grouping,
                           args.tie_min_reads, args.min_read_quality, args.cut_at_v,
                           args.receptor)
    # No consensus file when no cluster was big enough to assemble: every pool then
    # gets "No consensus".
    return write_contract(args.consensus, args.plan, args.manifest, args.split, args.min_share,
                          args.min_side_reads, args.min_side_share)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
