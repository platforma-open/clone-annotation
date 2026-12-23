---
"@platforma-open/milaboratories.clone-annotation.kind": minor
"@platforma-open/milaboratories.clone-annotation.model": minor
"@platforma-open/milaboratories.clone-annotation.software": minor
"@platforma-open/milaboratories.clone-annotation.ui": minor
"@platforma-open/milaboratories.clone-annotation.workflow": minor
"@platforma-open/milaboratories.clone-annotation.block": minor
---

T-cell receptor (TCR) support. A new Receptor setting says what the set holds: antibodies (default),
TCR-αβ or TCR-γδ. Tables, tooltips and exported columns name the receptor and its chains, so blocks
downstream read the clones as T-cell receptors. TCR is numbered by IMGT, and the species list shows
those with TCR genes. In a TCR run, file names can give the chain as TRA, TRB, TRG, TRD, alpha,
beta, gamma or delta. A sequence of another receptor than the one set fails with the reason "Other receptor".
