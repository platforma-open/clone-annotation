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
 * The input form a set is read as. Declared by the scientist, never sniffed from the files.
 */
export type InputForm =
  | "trace"
  | "fastaNt"
  | "fastaAa"
  | "fastqNt"
  | "fastqOnt"
  | "tableNt"
  | "tableAa";

/**
 * One record per file, many records in one file matched on their headers, many
 * reads of one clone per file (the long-read forms), or one clone per table row.
 */
export type FileShape = "perFile" | "combined" | "manyReads" | "table";

/** Which chains a table row holds. `detect`: one column, its chain read from the sequence. */
export type TableChains = "heavyLight" | "heavy" | "light" | "detect";

/** A sequence column's role. `single` is the one column of `detect`. */
export type TableSlot = "heavy" | "light" | "single";

/** The columns that name a row: a Sequence ID, or a well with an optional plate. */
export type TableIdentity =
  | { kind: "name"; column?: string }
  | { kind: "well"; wellColumn?: string; plateColumn?: string };

/** Columns holding genes the file already names. */
export type TableGenes = { v?: string; j?: string };

/**
 * What a table's columns mean. Columns are named by their header, so a mapping
 * outlives the file. It may be incomplete: the model decides when it can run.
 */
export type TableMapping = {
  identity: TableIdentity;
  chains: TableChains;
  sequences: Partial<Record<TableSlot, string>>;
  /** Amino-acid tables only: MiXCR calls the genes of a nucleotide one. */
  genes?: Partial<Record<TableSlot, TableGenes>>;
  /** Columns carried along, each under its header. */
  properties: { column: string; type: PropertyType }[];
};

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

  /** What the columns of a table mean. Used by the table forms only. */
  tableMapping?: TableMapping;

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
};

const NUMBERING_SCHEMES: NumberingScheme[] = ["imgt", "kabat", "chothia"];
const EXPORT_WELLS: ExportWells[] = ["passed", "passedAndWarning", "all"];
const INPUT_FORMS: InputForm[] = [
  "trace",
  "fastaNt",
  "fastaAa",
  "fastqNt",
  "fastqOnt",
  "tableNt",
  "tableAa",
];
const FILE_SHAPES: FileShape[] = ["perFile", "combined", "manyReads", "table"];
const TABLE_CHAINS: TableChains[] = ["heavyLight", "heavy", "light", "detect"];
const TABLE_SLOTS: TableSlot[] = ["heavy", "light", "single"];
const PROPERTY_TYPES: PropertyType[] = ["Long", "Double", "String"];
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

function asObject(value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error(`${field} must be an object`);
  return value as Record<string, unknown>;
}

function required<T>(value: T | undefined, field: string): T {
  if (value === undefined) throw new Error(`${field} is required`);
  return value;
}

function parseTableIdentity(value: unknown): TableIdentity {
  const field = "tableMapping.identity";
  const identity = asObject(value, field);
  if (identity.kind === "name")
    return { kind: "name", column: asString(identity.column, `${field}.column`) };
  if (identity.kind === "well")
    return {
      kind: "well",
      wellColumn: asString(identity.wellColumn, `${field}.wellColumn`),
      plateColumn: asString(identity.plateColumn, `${field}.plateColumn`),
    };
  throw new Error(`${field}.kind must be one of: name, well`);
}

/** One parsed value per slot. A slot the contract does not name is refused: dropping it
 * would run the table without a column its author mapped. */
function parseBySlot<T>(
  value: unknown,
  field: string,
  parse: (value: unknown, field: string) => T | undefined,
): Partial<Record<TableSlot, T>> {
  const slots: Partial<Record<TableSlot, T>> = {};
  for (const [key, v] of Object.entries(asObject(value, field))) {
    const slot = required(asOneOf(key, TABLE_SLOTS, `${field} key`), field);
    const parsed = parse(v, `${field}.${slot}`);
    if (parsed !== undefined) slots[slot] = parsed;
  }
  return slots;
}

function parseTableMapping(value: unknown): TableMapping | undefined {
  if (value === undefined) return undefined;
  const mapping = asObject(value, "tableMapping");
  const { genes, properties } = mapping;
  if (!Array.isArray(properties)) throw new Error("tableMapping.properties must be a list");
  return {
    identity: parseTableIdentity(mapping.identity),
    chains: required(
      asOneOf(mapping.chains, TABLE_CHAINS, "tableMapping.chains"),
      "tableMapping.chains",
    ),
    sequences: parseBySlot(mapping.sequences, "tableMapping.sequences", asString),
    genes:
      genes === undefined
        ? undefined
        : parseBySlot(genes, "tableMapping.genes", (v, field) => {
            const pair = asObject(v, field);
            return { v: asString(pair.v, `${field}.v`), j: asString(pair.j, `${field}.j`) };
          }),
    properties: properties.map((p, i) => {
      const field = `tableMapping.properties[${i}]`;
      const { column, type } = asObject(p, field);
      return {
        column: required(asString(column, `${field}.column`), `${field}.column`),
        type: required(asOneOf(type, PROPERTY_TYPES, `${field}.type`), `${field}.type`),
      };
    }),
  };
}

/** A key the contract does not name is dropped by not being read. */
function parseInitializationParams(value: unknown): BlockParams {
  assertParamsObject(value);

  const {
    form,
    fileShape,
    namePattern,
    tableMapping,
    qualityThreshold,
    numberingScheme,
    species,
    exportWells,
  } = value;

  if (qualityThreshold !== undefined) {
    if (typeof qualityThreshold !== "number" || !Number.isFinite(qualityThreshold))
      throw new Error("qualityThreshold must be a number");
    if (qualityThreshold < 0) throw new Error("qualityThreshold must not be negative");
  }

  return {
    form: asOneOf(form, INPUT_FORMS, "form"),
    fileShape: asOneOf(fileShape, FILE_SHAPES, "fileShape"),
    namePattern: asString(namePattern, "namePattern"),
    tableMapping: parseTableMapping(tableMapping),
    qualityThreshold: qualityThreshold as number | undefined,
    numberingScheme: asOneOf(numberingScheme, NUMBERING_SCHEMES, "numberingScheme"),
    species: asOneOf(species, SPECIES, "species"),
    exportWells: asOneOf(exportWells, EXPORT_WELLS, "exportWells"),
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
