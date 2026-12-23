import type {
  NumberingScheme,
  Receptor,
  Species,
} from "@platforma-open/milaboratories.clone-annotation.kind";

export const DEFAULT_RECEPTOR: Receptor = "IG";

export const RECEPTOR_OPTIONS = [
  { label: "Antibody", value: "IG" },
  { label: "TCR-αβ", value: "TCRAB" },
  { label: "TCR-γδ", value: "TCRGD" },
] as const satisfies { label: string; value: Receptor }[];

/**
 * What a receptor's two sides and the whole molecule are called. The report keeps the
 * names "heavy" (the chain with a D gene) and "light" for every receptor.
 */
export const RECEPTOR_WORDS: Record<
  Receptor,
  { heavy: string; light: string; molecule: string; molecules: string }
> = {
  IG: { heavy: "Heavy", light: "Light", molecule: "antibody", molecules: "antibodies" },
  TCRAB: {
    heavy: "Beta",
    light: "Alpha",
    molecule: "T-cell receptor",
    molecules: "T-cell receptors",
  },
  TCRGD: {
    heavy: "Delta",
    light: "Gamma",
    molecule: "T-cell receptor",
    molecules: "T-cell receptors",
  },
};

export function isTcr(receptor: Receptor | undefined): boolean {
  return (receptor ?? DEFAULT_RECEPTOR) !== "IG";
}

/** The scheme a run numbers with: ANARCI numbers T-cell receptors under IMGT only. */
export function runNumberingScheme(data: {
  receptor?: Receptor;
  numberingScheme?: NumberingScheme;
}): NumberingScheme | undefined {
  return isTcr(data.receptor) ? "imgt" : data.numberingScheme;
}

// MiXCR's library holds no light-chain genes for alpaca and spalax, so their antibody
// labels say so.
const SPECIES_OPTIONS: { label: string; value: Species; igNote?: string }[] = [
  { label: "Alpaca (Vicugna pacos)", value: "alpaca", igNote: "heavy-chain genes only" },
  { label: "Atlantic salmon (Salmo salar)", value: "salmon" },
  { label: "Blind mole rat (Spalax galili)", value: "spalax", igNote: "heavy-chain genes only" },
  { label: "Chicken (Gallus gallus)", value: "gallus" },
  { label: "Cynomolgus macaque (Macaca fascicularis)", value: "mfas" },
  { label: "Dog (Canis lupus familiaris)", value: "dog" },
  { label: "Human (Homo sapiens)", value: "hsa" },
  { label: "Llama (Lama glama)", value: "lama" },
  { label: "Mouse (Mus musculus)", value: "mmu" },
  { label: "Pig (Sus scrofa)", value: "pig" },
  { label: "Rabbit (Oryctolagus cuniculus)", value: "rabbit" },
  { label: "Rat (Rattus norvegicus)", value: "rat" },
  { label: "Rhesus macaque (Macaca mulatta)", value: "mmul" },
  { label: "Sheep (Ovis aries)", value: "sheep" },
];

// The species MiXCR's library has both chains' genes for.
const TCR_SPECIES: Record<Exclude<Receptor, "IG">, Species[]> = {
  TCRAB: ["hsa", "mmu", "rat", "mmul", "mfas", "spalax"],
  TCRGD: ["hsa", "mmu"],
};

/** The species a receptor can be aligned for. */
export function speciesOptionsFor(
  receptor: Receptor | undefined,
): { label: string; value: Species }[] {
  if (receptor === undefined || receptor === "IG") {
    return SPECIES_OPTIONS.map(({ label, value, igNote }) => ({
      label: igNote ? `${label}, ${igNote}` : label,
      value,
    }));
  }
  const known = TCR_SPECIES[receptor];
  return SPECIES_OPTIONS.filter((o) => known.includes(o.value)).map(({ label, value }) => ({
    label,
    value,
  }));
}

/** Why a run can't use this species, or undefined where it can. A species that is not set
 * runs as human. */
export function speciesIssue(
  receptor: Receptor | undefined,
  species: Species | undefined,
): string | undefined {
  if (species === undefined) return undefined;
  return speciesOptionsFor(receptor).some((o) => o.value === species)
    ? undefined
    : "No T-cell receptor genes for this species";
}
