---
"@platforma-open/milaboratories.clone-annotation.kind": minor
"@platforma-open/milaboratories.clone-annotation.model": minor
"@platforma-open/milaboratories.clone-annotation.ui": minor
"@platforma-open/milaboratories.clone-annotation.workflow": minor
"@platforma-open/milaboratories.clone-annotation.software": minor
"@platforma-open/milaboratories.clone-annotation.block": minor
---

Add "Assemble clones by", which picks the gene feature two wells must share to count as one clone. The whole domain stays the default, so existing projects keep the clones they had. A feature that covers several regions gets a sequence column of its own, and it is then the chain's main sequence.

Add "Impute non-covered parts", offered when the assembling feature leaves regions outside it. It completes the whole domain where the read fell short, from the declared reference where the clone matches one and from the germline of its V and J genes otherwise. The filled letters are written in lower case, kept in columns of their own, and never take part in clone identity.
