# Overview

Takes the sequencing files of individually picked clones, in whatever form they arrived, and returns
annotated antibody sequences carrying their plate and well identity and a quality assessment. Built
for low-throughput discovery — hybridoma supernatants, single sorted B cells, phage picks — where
every clone is one well on a plate and every well is read on a capillary sequencer. Sequences are
accepted as Sanger traces — ABIF (`.ab1`, `.abi`, `.ab`) or SCF — or as FASTA (nucleotide or amino
acid) or FASTQ files, gzipped or plain. Sequences that are already called can also come as one table:
CSV, TSV or XLSX, nucleotide or amino acid.

The usual route for this material is a folder of files and a spreadsheet, reconciled by hand. This
block takes both and keeps the link between them, so a binding measurement stays attached to the
sequence it belongs to.

## From Files To Clones

You declare how the file names are built, for example `{{Plate}}/{{Well}}_{{Chain}}_{{Direction}}.ab1`.
The pattern matches against the whole path below the folder you selected, not just the file name, so
the plate can be a directory rather than part of the name. That is the common shape for data coming
off a sequencing service.

Only files matching the pattern are imported. Files that do not match are shown in the table rather
than dropped quietly, so you can see what will be left out before you import. Two files landing on
the same plate, well, chain and direction are reported as a collision, and files that match nothing
are listed on their own.

## From A Table To Clones

A table holds one clone per row. You say what its columns mean:

- **Name:** a sequence ID, or a well with an optional plate. Wells also give you the plate map.
- **Sequences:** a heavy and a light column, only one of them, or one column where the block detects
  the chain.
- **V and J genes:** optional, for amino acid tables. Names such as `IGHV3-23*01` are taken from the
  table and are not checked against the sequence. For nucleotide tables, MiXCR finds the genes.
- **Properties:** any other columns to carry to the results, such as affinity or expression.

The block checks every row before you run it, and lists the rows it cannot use with the reason. Each
name must stand for one clone, so the same name on two different rows stops the import. For XLSX, the
first sheet is read.

Use this block for a table of picked antibody clones. For TCR sequences, or for repertoire tables with
counts per sample, use the `Import V(D)J Data` block.

## Per-Well Measurements

A spreadsheet of readings — ELISA values, titres, a cluster label, anything measured per well — joins
onto the clones on plate and well. You pick the identifier columns and say which of the rest to carry
and as what type. The block guesses all of this from the sheet and lets you correct it.

Both directions of failure are reported. Sheet rows that reach no clone are listed, and clones that
no row reached are listed too, so a silent mismatch between a plate map and a file set cannot pass
unnoticed.

## Reading, Merging And Annotating

Tracy reads the traces, handling ABIF and SCF through one reader, and keeps per-position quality.
Forward and reverse reads of the same chain merge into one consensus. A quality threshold decides
what is kept, and everything set aside is listed with its reason rather than disappearing.

ANARCI then numbers each sequence, giving framework and CDR boundaries and the observed chain. MiXCR
aligns it to germline genes, giving the V, D and J calls. Where the observed chain disagrees with the one the file name asserted, the block
says so instead of trusting the label. Sequences MiXCR cannot describe are listed.

## Pairing And Collapse

A well's heavy and light sequences become one clone, matched on a convention you declare. Single
domain material passes through whole, and anything that cannot be paired is listed.

Clones that are letter-for-letter identical collapse into one variant. Every well behind a variant
stays reachable, each measurement keeps its per-well values alongside a summary, and a variant whose
wells disagree on a reading is flagged. Collapse is exact identity only — looser grouping is the
`Redefine Clonotypes` block's job, downstream.

## Output

A standard V(D)J sequence set, in the vocabulary every other block already reads, so `Sequence
Browser`, `Sequence Properties` and the rest consume it with no special handling.

The same chains can be downloaded as an [AIRR Rearrangement](https://docs.airr-community.org/en/stable/datarep/rearrangements.html)
file with **Export AIRR** on the Results page, for tools outside the platform. It holds the clones
table: one row per clone and chain, in the same order. Each row is named by the clone label and the locus, for example `C-ABCDE|IGH`, and carries the
clone label as `cell_id`, so readers that pair chains by cell pair the clone's heavy and light.
The row also lists the clone's wells, their count, the mean read quality and every measurement
from the sheet or the table, with the same value the clones table shows.

Trace reading, merging and alignment use Tracy, part of
[GEAR Genomics](https://www.gear-genomics.com/) and developed at EMBL. Please cite:

> Rausch, T., Fritz, M. H., Untergasser, A., & Benes, V. (2020). Tracy: basecalling, alignment,
> assembly and deconvolution of sanger chromatogram trace files. *BMC Genomics* **21**, 230.
> [https://doi.org/10.1186/s12864-020-6635-8](https://doi.org/10.1186/s12864-020-6635-8)

MiXCR is developed by MiLaboratories Inc. It aligns each sequence to germline genes. For more
information, please see the [MiXCR website](https://mixcr.com/) and cite:

> Bolotin, D., Poslavsky, S., Mitrophanov, I. et al. MiXCR: software for comprehensive adaptive
> immunity profiling. _Nat Methods_ **12**, 380–381 (2015)
> [https://doi.org/10.1038/nmeth.3364](https://doi.org/10.1038/nmeth.3364)

Residue numbering, region boundaries and the chain call use [ANARCI](https://github.com/oxpig/ANARCI):

> Dunbar J and Deane CM. *ANARCI: antigen receptor numbering and receptor classification.*
> Bioinformatics, 32(2):298-300 (2016).
> [https://doi.org/10.1093/bioinformatics/btv552](https://doi.org/10.1093/bioinformatics/btv552)
