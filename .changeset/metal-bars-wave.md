---
"@platforma-open/milaboratories.clone-annotation.software": minor
"@platforma-open/milaboratories.clone-annotation.workflow": minor
"@platforma-open/milaboratories.clone-annotation.model": minor
"@platforma-open/milaboratories.clone-annotation.kind": minor
"@platforma-open/milaboratories.clone-annotation.ui": minor
"@platforma-open/milaboratories.clone-annotation.block": minor
---

Adds the "FASTQ, nanopore" input type: the many reads of each well are grouped by CDR3, built into consensus sequences, and each chain is called from them.

- Every file of a well, or of a well and chain when the file names give one, is read together. Reads are cut at the start of their V gene, and reads under the Quality threshold (10 by default for nanopore) are dropped.
- Each chain's call is its largest productive consensus. A well fails when two consensuses compete, when the main one holds too small a share of the reads, or when it has a frameshift or a stop codon. When the file names give the chain, that chain is called, and a file holding the other chain is flagged.
- Opening a row of the Sequences table lists every consensus of that file per chain, with its reads, share, flags and the other wells that call or list it.

Updating will require re-running the block once.
