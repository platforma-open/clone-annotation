import { assertParamsObject, defineBlockKind } from "@platforma-sdk/block-kind";
import { name, version } from "../package.json" with { type: "json" };

/** How a property's values are read. A number, a label and a date do not summarise alike. */
export type PropertyType = "Long" | "Double" | "String";

/** One column carried from the sheet, with the values it held per clone. */
export type Property = {
  /** The column name as it arrived. */
  name: string;
  type: PropertyType;
  /** Values by clone key, `plate\u0000well`. A clone with no value is simply absent. */
  values: Record<string, string>;
};

/** Region numbering conventions ANARCI implements. */
export type NumberingScheme = "imgt" | "kabat" | "chothia";

/** Which well verdicts reach the exported variants. */
export type ExportWells = "passed" | "passedAndWarning" | "all";

/**
 * The feature two wells must share, letter for letter, to be one clone. Spelled as
 * mixcr-clonotyping spells it, so the feature a clone travels under means the same in
 * both blocks: a region name, a `X_TO_FR4` alias, or a `{XBegin:YEnd}` range.
 */
export type AssembleClonesBy =
  | "VDJRegion"
  | "CDR3"
  | "CDR1_TO_FR4"
  | "FR2_TO_FR4"
  | "CDR2_TO_FR4"
  | "FR3_TO_FR4"
  | "CDR3_TO_FR4"
  | "{FR1Begin:CDR3End}"
  | "{CDR1Begin:CDR3End}"
  | "{FR2Begin:CDR3End}"
  | "{CDR2Begin:CDR3End}"
  | "{FR3Begin:CDR3End}";

/**
 * The input form a set is read as. Declared by the scientist, never sniffed from the files.
 */
export type InputForm = "trace" | "fastaNt" | "fastaAa" | "fastqNt" | "fastqOnt";

/**
 * One record per file, many records in one file matched on their headers, or many
 * reads of one clone per file (the long-read forms).
 */
export type FileShape = "perFile" | "combined" | "manyReads";

/**
 * Species MiXCR can align against out of its bundled reference library. Spelled
 * the way MiXCR takes them, so nothing has to translate the value on the way.
 *
 * The library does not cover every locus for every species: `alpaca` and
 * `spalax` hold heavy chains only, and `gallus` has lambda but no kappa.
 */
export type Species =
  | "alpaca"
  | "salmon"
  | "spalax"
  | "gallus"
  | "mfas"
  | "dog"
  | "hsa"
  | "lama"
  | "mmu"
  | "pig"
  | "rabbit"
  | "rat"
  | "mmul"
  | "sheep";

/**
 * This block's init-params contract. Everything is optional so a block created by
 * hand starts empty; the fields exist for a project template to carry a lab's own
 * conventions.
 */
export type BlockParams = {
  /** Which input form the set is read as. Chooses the reader; the whole tail is shared. */
  form?: InputForm;

  /** One record per file, or many per file. A template that drops it reopens a combined set as per-file. */
  fileShape?: FileShape;

  /** How a path divides into plate, well and chain, e.g. `{{Plate}}/{{Well}}_{{Chain}}.ab1`. */
  namePattern?: string;

  /** Per-position Phred floor. Below it a sequence is set aside with a reason, not dropped. */
  qualityThreshold?: number;

  /** Region numbering convention; travels with the result as `pl7.app/vdj/numberingSchema`. */
  numberingScheme?: NumberingScheme;

  /**
   * Which germline library to align against. Regions, chain and translation do
   * not depend on it, so material no library covers still annotates.
   */
  species?: Species;

  /** Which wells' clones are exported, by their QC verdict. */
  exportWells?: ExportWells;

  /** The feature two wells must share to be one clone. Absent: the whole domain. */
  assembleClonesBy?: AssembleClonesBy;

  /**
   * Whether the regions outside that feature are completed from the germline, or from
   * the declared reference where a clone has one. Filled letters are lowercase.
   */
  imputeGermline?: boolean;
};

const NUMBERING_SCHEMES: NumberingScheme[] = ["imgt", "kabat", "chothia"];
const EXPORT_WELLS: ExportWells[] = ["passed", "passedAndWarning", "all"];
export const ASSEMBLE_CLONES_BY: AssembleClonesBy[] = [
  "VDJRegion",
  "CDR3",
  "CDR1_TO_FR4",
  "FR2_TO_FR4",
  "CDR2_TO_FR4",
  "FR3_TO_FR4",
  "CDR3_TO_FR4",
  "{FR1Begin:CDR3End}",
  "{CDR1Begin:CDR3End}",
  "{FR2Begin:CDR3End}",
  "{CDR2Begin:CDR3End}",
  "{FR3Begin:CDR3End}",
];
const INPUT_FORMS: InputForm[] = ["trace", "fastaNt", "fastaAa", "fastqNt", "fastqOnt"];
const FILE_SHAPES: FileShape[] = ["perFile", "combined", "manyReads"];
const SPECIES: Species[] = [
  "alpaca",
  "salmon",
  "spalax",
  "gallus",
  "mfas",
  "dog",
  "hsa",
  "lama",
  "mmu",
  "pig",
  "rabbit",
  "rat",
  "mmul",
  "sheep",
];

function asString(value: unknown, field: string): string | undefined {
  if (value === undefined) return undefined;
  if (typeof value !== "string") throw new Error(`${field} must be a string`);
  return value;
}

function asOneOf<T extends string>(value: unknown, allowed: T[], field: string): T | undefined {
  if (value === undefined) return undefined;
  if (typeof value !== "string" || !allowed.includes(value as T))
    throw new Error(`${field} must be one of: ${allowed.join(", ")}`);
  return value as T;
}

/** A key the contract does not name is dropped by not being read. */
function parseInitializationParams(value: unknown): BlockParams {
  assertParamsObject(value);

  const {
    form,
    fileShape,
    namePattern,
    qualityThreshold,
    numberingScheme,
    species,
    exportWells,
    assembleClonesBy,
    imputeGermline,
  } = value;

  if (imputeGermline !== undefined && typeof imputeGermline !== "boolean")
    throw new Error("imputeGermline must be a boolean");

  if (qualityThreshold !== undefined) {
    if (typeof qualityThreshold !== "number" || !Number.isFinite(qualityThreshold))
      throw new Error("qualityThreshold must be a number");
    if (qualityThreshold < 0) throw new Error("qualityThreshold must not be negative");
  }

  return {
    form: asOneOf(form, INPUT_FORMS, "form"),
    fileShape: asOneOf(fileShape, FILE_SHAPES, "fileShape"),
    namePattern: asString(namePattern, "namePattern"),
    qualityThreshold: qualityThreshold as number | undefined,
    numberingScheme: asOneOf(numberingScheme, NUMBERING_SCHEMES, "numberingScheme"),
    species: asOneOf(species, SPECIES, "species"),
    exportWells: asOneOf(exportWells, EXPORT_WELLS, "exportWells"),
    assembleClonesBy: asOneOf(assembleClonesBy, ASSEMBLE_CLONES_BY, "assembleClonesBy"),
    imputeGermline: imputeGermline as boolean | undefined,
  };
}

// Identity (`name`/`version`) comes from this package's own `package.json`, so
// the on-wire `{name}@{version}` reference can never drift from what npm
// publishes; the bundler inlines the JSON import.
export const kind = defineBlockKind<BlockParams>({
  name,
  version,
  parseInitializationParams,
});
