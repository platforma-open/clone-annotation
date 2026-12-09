const BASES = "TCAG";
const AMINO = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG";

const CODONS: Record<string, string> = {};
for (let i = 0; i < 64; i++) {
  const codon = BASES[i >> 4] + BASES[(i >> 2) & 3] + BASES[i & 3];
  CODONS[codon] = AMINO[i];
}

/** Translate a nucleotide sequence from its first base; a trailing partial codon is dropped. */
export function translateDNA(nt: string): string {
  const s = nt.toUpperCase();
  let out = "";
  for (let i = 0; i + 3 <= s.length; i += 3) out += CODONS[s.substring(i, i + 3)] ?? "X";
  return out;
}
