---
"@platforma-open/milaboratories.clone-annotation.software": minor
"@platforma-open/milaboratories.clone-annotation.workflow": minor
"@platforma-open/milaboratories.clone-annotation.model": minor
"@platforma-open/milaboratories.clone-annotation.kind": minor
"@platforma-open/milaboratories.clone-annotation.ui": minor
"@platforma-open/milaboratories.clone-annotation.block": minor
---

Adds table input: one CSV, TSV or XLSX file with one clone per row, nucleotide or amino acid.

- You choose the columns for the clone name (a sequence ID, or a well and plate), the heavy and light sequences, and any properties to carry to the results. An amino acid table can also give the V and J genes.
- Every row is checked before the run. Rows that cannot be used are listed with the reason.
- Memory for numbering and annotation now grows with the size of the input, for every input type.
