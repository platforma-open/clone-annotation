"""The reads stage of the many-reads forms (nanopore), around mitool's consensus
assembler.

Usage:
  many_reads.py pools <files_dir> <plan.json>
      One FASTQ per pool, `p<index>.fastq`, for `mitool parse`, and `prestep.json`
      with the reads of every file and pool.
  many_reads.py contract <consensus.fastq> <plan.json> <manifest.json> <prestep.json>
      The reads-stage contract the shared tail reads, from the exported consensuses.

`pools` is where filtering and orienting will go. Until then every read passes.
"""

import json
import pathlib
import sys

from read_fasta import COMPLEMENT, MIN_PROTEIN, open_text, translate

POOL_ID = "p%05d"


def write_pools(files_dir, plan_path):
    """Writes each pool's reads, from every file of the pool, as one plain FASTQ named
    by the pool. Every pool gets a file, an empty one when its files hold no read, so
    the workflow can name them before the job runs."""
    files = pathlib.Path(files_dir)
    plan = json.loads(pathlib.Path(plan_path).read_text())
    file_reads, groups = {}, {}
    for index, pool in enumerate(plan):
        pool_id = POOL_ID % index
        passed = 0
        with open(pool_id + ".fastq", "w") as out:
            for file_id in pool.get("files", []):
                path = files / file_id
                lines = 0
                if path.exists():
                    with open_text(path) as handle:
                        for line in handle:
                            out.write(line if line.endswith("\n") else line + "\n")
                            lines += 1
                file_reads[file_id] = lines // 4
                passed += lines // 4
        groups[pool_id] = {"passed": passed}
    pathlib.Path("prestep.json").write_text(json.dumps({"files": file_reads, "groups": groups}))
    return 0


def read_consensuses(path):
    """The exported consensuses by pool. A header reads `@<index> W=<reads> CELL|<pool>`:
    W is the number of reads the consensus was built from. Sorted by reads, then by
    sequence, so the result does not depend on the order mitool wrote them in."""
    by_pool = {}
    lines = pathlib.Path(path).read_text().splitlines()
    for i in range(0, len(lines) - 3, 4):
        fields = lines[i][1:].split()
        support = next((f[2:] for f in fields if f.startswith("W=")), None)
        pool = next((f.split("|", 1)[1] for f in fields if f.startswith("CELL|")), None)
        if support is None or pool is None:
            continue
        by_pool.setdefault(pool, []).append({
            "bases": lines[i + 1].strip().upper(),
            "quality": lines[i + 3].strip(),
            "readSupport": int(float(support)),
        })
    for consensuses in by_pool.values():
        consensuses.sort(key=lambda c: (-c["readSupport"], c["bases"]))
    return by_pool


def mean_quality(quality):
    return round(sum(ord(c) - 33 for c in quality) / len(quality), 1) if quality else 0.0


def write_contract(consensus_path, plan_path, manifest_path, prestep_path):
    """One sequence per pool: for now the consensus built from the most reads. Every
    consensus of the pool is listed as a candidate for the calling stage."""
    plan = json.loads(pathlib.Path(plan_path).read_text())
    manifest = json.loads(pathlib.Path(manifest_path).read_text())
    prestep = json.loads(pathlib.Path(prestep_path).read_text())
    by_pool = read_consensuses(consensus_path)

    sequences, set_aside, reads, nucleotides, frames = [], [], [], [], []
    for index, pool in enumerate(plan):
        seq_id = "s%05d" % index
        pool_id = POOL_ID % index
        consensuses = by_pool.get(pool_id, [])
        paths = [manifest[f]["path"] for f in pool.get("files", []) if f in manifest]
        base = {
            "id": seq_id,
            "plate": pool.get("plate", ""),
            "well": pool.get("well", ""),
            "chain": pool.get("chain", ""),
            "pairKey": pool.get("pairKey", ""),
            "extraReads": 0,
            "candidates": [{"id": "%s.c%d" % (seq_id, k + 1), "readSupport": c["readSupport"],
                            "length": len(c["bases"])} for k, c in enumerate(consensuses)],
        }
        for file_id in pool.get("files", []):
            if file_id not in manifest:
                continue
            row = {"id": file_id, "path": manifest[file_id]["path"],
                   "plate": manifest[file_id]["plate"],
                   "reads": prestep["files"].get(file_id, 0)}
            if consensuses:
                reads.append(dict(row, kept=True, qualitySource="none"))
            else:
                set_aside.append(dict(row, reason="No consensus"))
        if not consensuses:
            sequences.append(dict(base, source="none", reads=[], reason="No consensus"))
            continue
        top = consensuses[0]
        bases = top["bases"]
        sequences.append(dict(base, source="consensus", reads=paths, length=len(bases),
                              meanQuality=mean_quality(top["quality"]), qualityScale="read",
                              readSupport=top["readSupport"]))
        nucleotides.append(">%s\n%s\n" % (seq_id, bases))
        reverse = bases.translate(COMPLEMENT)[::-1]
        for frame in range(6):
            protein = translate((bases if frame < 3 else reverse)[frame % 3:])
            if len(protein) >= MIN_PROTEIN:
                frames.append(">%s|%d\n%s\n" % (seq_id, frame, protein))

    pathlib.Path("sequences.fasta").write_text("".join(nucleotides))
    pathlib.Path("frames.fasta").write_text("".join(frames))
    pathlib.Path("report.json").write_text(json.dumps({
        "reads": sorted(reads, key=lambda r: r["path"]),
        "setAside": sorted(set_aside, key=lambda s: s["path"]),
        "sequences": sequences,
    }, indent=2))
    pathlib.Path("peaks.json").write_text("{}")
    # Read Quality's per-well rows come with the filter step; header only until then.
    pathlib.Path("reads.tsv").write_text("readKey\tplate\tmeanQuality\tusableLength\n")
    return 0


def main(argv):
    if len(argv) > 1 and argv[1] == "pools":
        return write_pools(argv[2], argv[3])
    if len(argv) > 1 and argv[1] == "contract":
        return write_contract(argv[2], argv[3], argv[4], argv[5])
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
