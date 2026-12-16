# @platforma-open/milaboratories.clone-annotation.kind

## 1.2.0

### Minor Changes

- bc2e58f: Adds the "FASTQ, nanopore" input type: the many reads of each well are grouped by CDR3, built into consensus sequences, and each chain is called from them.

  - Every file of a well, or of a well and chain when the file names give one, is read together. Reads are cut at the start of their V gene, and reads under the Quality threshold (10 by default for nanopore) are dropped.
  - Each chain's call is its largest productive consensus. A well fails when two consensuses compete, when the main one holds too small a share of the reads, or when it has a frameshift or a stop codon. When the file names give the chain, that chain is called, and a file holding the other chain is flagged.
  - Opening a row of the Sequences table lists every consensus of that file per chain, with its reads, share, flags and the other wells that call or list it.

  Updating will require re-running the block once.

## 1.1.1

### Patch Changes

- 7516a4f: SDK upgrade: sequence-viewer search + folder upload

## 1.1.0

### Minor Changes

- 2721e3b: Accept FASTA and FASTQ input, beside Sanger traces:

  - FASTA, nucleotide and amino acid. An amino-acid set is numbered as protein, carries no germline, and collapses clones on the amino-acid sequence.
  - FASTQ, nucleotide (one read per clone), trimmed by the quality floor.
  - Each form reads either per-well files or one combined file, with identity taken from the file path or the record header.
  - Gzipped input files are read directly.

## 1.0.2

### Patch Changes

- 4b10a8d: Initial software release

## 1.0.1

### Patch Changes

- 9d25675: Initial release
