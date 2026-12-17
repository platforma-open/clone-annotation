# @platforma-open/milaboratories.clone-annotation.model

## 1.6.1

## 1.6.0

### Minor Changes

- bc2e58f: Adds the "FASTQ, nanopore" input type: the many reads of each well are grouped by CDR3, built into consensus sequences, and each chain is called from them.

  - Every file of a well, or of a well and chain when the file names give one, is read together. Reads are cut at the start of their V gene, and reads under the Quality threshold (10 by default for nanopore) are dropped.
  - Each chain's call is its largest productive consensus. A well fails when two consensuses compete, when the main one holds too small a share of the reads, or when it has a frameshift or a stop codon. When the file names give the chain, that chain is called, and a file holding the other chain is flagged.
  - Opening a row of the Sequences table lists every consensus of that file per chain, with its reads, share, flags and the other wells that call or list it.

  Updating will require re-running the block once.

### Patch Changes

- Updated dependencies [bc2e58f]
  - @platforma-open/milaboratories.clone-annotation.kind@1.2.0

## 1.5.0

### Minor Changes

- 7e59799: Support synthetic parent annotation

## 1.4.0

### Minor Changes

- 620d011: Export the clones table's chains as an AIRR Rearrangement file

## 1.3.2

### Patch Changes

- d6bb9b2: Fix workflow failure with large number of files

## 1.3.1

### Patch Changes

- 7516a4f: SDK upgrade: sequence-viewer search + folder upload
- Updated dependencies [7516a4f]
  - @platforma-open/milaboratories.clone-annotation.kind@1.1.1

## 1.3.0

## 1.2.2

### Patch Changes

- f78c94f: Add a raw trace view on the Files tab. Open any uploaded Sanger file (.ab1/.scf) to
  see its full-length chromatogram and read quality, with the Mott-trimmed ends marked —
  the read as the instrument wrote it, before trimming and the consensus merge.

## 1.2.1

### Patch Changes

- 4a19ec9: Support remote file upload

## 1.2.0

### Minor Changes

- 2721e3b: Accept FASTA and FASTQ input, beside Sanger traces:

  - FASTA, nucleotide and amino acid. An amino-acid set is numbered as protein, carries no germline, and collapses clones on the amino-acid sequence.
  - FASTQ, nucleotide (one read per clone), trimmed by the quality floor.
  - Each form reads either per-well files or one combined file, with identity taken from the file path or the record header.
  - Gzipped input files are read directly.

### Patch Changes

- Updated dependencies [2721e3b]
  - @platforma-open/milaboratories.clone-annotation.kind@1.1.0

## 1.1.0

### Minor Changes

- 30a75d8: Germline annotation

## 1.0.6

## 1.0.5

### Patch Changes

- 569c38a: Sequence viewer uses the block's quality threshold and opens only over selected clones; Plate View no longer shows two offset loaders while the plate map loads

## 1.0.4

## 1.0.3

### Patch Changes

- 2a5612c: Sequence viewer over the clones: opens the selected clones' Sanger traces from the Clones tab

## 1.0.2

### Patch Changes

- 4b10a8d: Initial software release
- Updated dependencies [4b10a8d]
  - @platforma-open/milaboratories.clone-annotation.kind@1.0.2

## 1.0.1

### Patch Changes

- 9d25675: Initial release
- Updated dependencies [9d25675]
  - @platforma-open/milaboratories.clone-annotation.kind@1.0.1
