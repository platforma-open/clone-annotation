"""Trim each consensus to its variable domain before the main MiXCR align.

A Sanger read of a receptor chain runs from the signal peptide through the V domain
and on into the constant region. With that 3' tail present, MiXCR over-extends V across the
whole read and never aligns D or J, so CDR3, FR4 and the D and J genes come back as
not-covered. ANARCI finds the domain by shape, so this cuts each read to the numbered
domain plus a small margin, and the main align then recovers D and J for every read,
whatever the tail is (the constant alignment that would anchor it may be absent or vector).
Only the main align's input is trimmed; the constant pass, the annotation and the viewer
still use the full consensus.

Usage: trim.py --sequences sequences.fasta --csv_h anarci_H.csv --csv_kl anarci_KL.csv --out trimmed.fasta
"""
import argparse

from annotate import (BUCKETS, MARGIN_NT, SCFV_ID_SEP, domain_nt_span, read_anarci, read_fasta,
                      reverse_complement, scfv_split)
from receptors import IG, RECEPTORS, split_buckets
from regions import SCHEMES


def trim(nucleotide, best):
    """The consensus cut to its domain, on the strand ANARCI numbered. The whole read is
    returned unchanged when there is no numbering to cut by, or the cut would be empty."""
    if best is None or not nucleotide:
        return nucleotide
    _bucket, frame, (_labels, residues, _score, start, _chain_type), _ = best
    strand = nucleotide if frame < 3 else reverse_complement(nucleotide)
    first, last = domain_nt_span(frame, start, residues)
    first = max(0, first - MARGIN_NT)
    last = min(len(strand), last + MARGIN_NT)
    return strand[first:last] if last > first else nucleotide


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--sequences", required=True, help="The consensus nucleotides, one per id")
    p.add_argument("--scheme", required=True, choices=SCHEMES)
    p.add_argument("--out", required=True, help="The trimmed FASTA for the main MiXCR align")
    p.add_argument("--receptor", choices=sorted(RECEPTORS), default=IG)
    for bucket in BUCKETS:
        p.add_argument("--csv_%s" % bucket.lower(), required=False)
    args = p.parse_args(argv)

    by_bucket, _other = split_buckets(
        {b: read_anarci(getattr(args, "csv_%s" % b.lower())) for b in BUCKETS}, args.receptor)
    nucleotides = read_fasta(args.sequences)
    with open(args.out, "w") as handle:
        for sid, nt in nucleotides.items():
            picks = scfv_split(sid, by_bucket, args.scheme)
            if len(picks) == 2:
                # An scFv read: one trimmed record per domain, keyed by side, so the
                # main align sees each as its own single-domain read.
                for pick in picks:
                    handle.write(">%s%s%s\n%s\n" % (sid, SCFV_ID_SEP, pick[0], trim(nt, pick)))
            else:
                handle.write(">%s\n%s\n" % (sid, trim(nt, picks[0] if picks else None)))


if __name__ == "__main__":
    main()
