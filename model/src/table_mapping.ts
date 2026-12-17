import type {
  InputForm,
  PropertyType,
  TableChains,
  TableMapping,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.kind";

/** The sequence columns each chain choice needs, in order. */
export const TABLE_SLOTS: Record<TableChains, TableSlot[]> = {
  heavyLight: ["heavy", "light"],
  heavy: ["heavy"],
  light: ["light"],
  detect: ["single"],
};

const SLOT_NAMES: Record<TableSlot, string> = {
  heavy: "heavy chain",
  light: "light chain",
  single: "sequence",
};

/** Forms read from a table, one clone per row. */
export function isTableForm(form: InputForm | undefined): boolean {
  return form === "tableNt" || form === "tableAa";
}

/** Forms that arrive as protein: no germline, and clones collapse on amino acids. */
export function isAminoAcidForm(form: InputForm | undefined): boolean {
  return form === "fastaAa" || form === "tableAa";
}

/** What still keeps a mapping from running, in the order the dialog asks for it. */
export function tableMappingIssues(mapping: TableMapping | undefined): string[] {
  if (mapping === undefined) return ["Select the columns of the table"];
  const issues: string[] = [];
  const { identity, chains, sequences } = mapping;
  if (identity.kind === "name" && !identity.column) issues.push("Select the Sequence ID column");
  if (identity.kind === "well" && !identity.wellColumn) issues.push("Select the Well column");
  for (const slot of TABLE_SLOTS[chains])
    if (!sequences[slot]) issues.push(`Select the ${SLOT_NAMES[slot]} column`);
  return [...issues, ...sharedColumnIssues(mapping)];
}

/** Two roles that were given one column. */
export function sharedColumnIssues({ identity, chains, sequences }: TableMapping): string[] {
  const issues: string[] = [];
  if (
    identity.kind === "well" &&
    identity.wellColumn &&
    identity.wellColumn === identity.plateColumn
  )
    issues.push("The well and the plate need different columns");
  if (chains === "heavyLight" && sequences.heavy && sequences.heavy === sequences.light)
    issues.push("The heavy and light chains need different columns");
  return issues;
}

/**
 * The mapping the run depends on. Columns of a chain choice no longer selected go, and
 * so do a nucleotide table's gene columns, so changing them does not make the block stale.
 */
export function runTableMapping(form: InputForm, mapping: TableMapping): TableMapping {
  const slots = TABLE_SLOTS[mapping.chains];
  const pick = <T>(bySlot: Partial<Record<TableSlot, T>>): Partial<Record<TableSlot, T>> =>
    Object.fromEntries(slots.flatMap((s) => (bySlot[s] ? [[s, bySlot[s]]] : [])));
  const named = slots.filter((s) => mapping.genes?.[s]?.v || mapping.genes?.[s]?.j);
  const genes = Object.fromEntries(named.map((s) => [s, mapping.genes?.[s]]));
  return {
    identity: mapping.identity,
    chains: mapping.chains,
    sequences: pick(mapping.sequences),
    ...(isAminoAcidForm(form) && named.length > 0 ? { genes } : {}),
    properties: mapping.properties,
  };
}

/** What the row check of a table is asked. */
export type TableCheckRequest = {
  /** Names the whole question. The answer carries it back. */
  key: string;
  aminoAcid: boolean;
  mapping: Pick<TableMapping, "identity" | "chains" | "sequences">;
};

/**
 * The row check a table needs, or undefined while the mapping is incomplete. Only the
 * columns that decide what a row becomes are in it, so adding a property asks nothing new.
 */
export function tableCheckRequest(
  file: string,
  form: InputForm,
  mapping: TableMapping | undefined,
): TableCheckRequest | undefined {
  if (mapping === undefined || tableMappingIssues(mapping).length > 0) return undefined;
  const { identity, chains, sequences } = runTableMapping(form, mapping);
  const aminoAcid = isAminoAcidForm(form);
  // Spelled out as a list, so the order the fields were written in does not matter.
  const id =
    identity.kind === "name"
      ? [identity.column]
      : [identity.wellColumn, identity.plateColumn ?? null];
  const columns = TABLE_SLOTS[chains].map((slot) => sequences[slot]);
  return {
    key: JSON.stringify([file, aminoAcid, identity.kind, id, chains, columns]),
    aminoAcid,
    mapping: { identity, chains, sequences },
  };
}

/** What the listing of a table's rows is asked: the row check's question, and the property
 * columns to show beside each row. */
export type TableRowsRequest = {
  key: string;
  aminoAcid: boolean;
  mapping: TableCheckRequest["mapping"] & { properties: { column: string }[] };
};

/** The listing of a table's rows, or undefined while the mapping is incomplete. */
export function tableRowsRequest(
  file: string,
  form: InputForm,
  mapping: TableMapping | undefined,
): TableRowsRequest | undefined {
  const check = tableCheckRequest(file, form, mapping);
  if (check === undefined || mapping === undefined) return undefined;
  const properties = mapping.properties.map(({ column }) => ({ column }));
  return {
    key: JSON.stringify([check.key, properties.map((p) => p.column)]),
    aminoAcid: check.aminoAcid,
    mapping: { ...check.mapping, properties },
  };
}

/** What a table's columns hold, read from every row. */
export type TableColumns = {
  /** The columns that can be mapped: those with a header of their own. */
  headers: string[];
  types: Record<string, PropertyType>;
  aminoAcid: string[];
  nucleotide: string[];
  /** Headers used more than once, which name no single column. */
  repeatedHeaders: string[];
  /** How many columns hold values under an empty header. */
  withoutHeader: number;
  rows: number;
  /** The sheet that was read and how many the workbook has. Absent for delimited text. */
  sheet?: string;
  sheets?: number;
};

/** How many rows have a problem, and where the first ones are in the file. */
export type TableRowsFound = { count: number; rows: number[] };

/** What a mapping makes of a table's rows. */
export type TableCheck = {
  rows: number;
  clones: number;
  /** Ids that stand on rows that differ. They stop the run. */
  conflictingIds: { count: number; ids: string[] };
  noId: TableRowsFound;
  noSequence: TableRowsFound;
  /** Verbatim copies of an earlier row. */
  repeats: TableRowsFound;
  missing: { heavy: TableRowsFound; light: TableRowsFound };
  /** The chains no row has. The run then reads the table as single chains, and none of its
   * rows fails for the missing one. */
  absent: TableSlot[];
  /** Rows with a sequence outside the declared alphabet. */
  unreadable: TableRowsFound;
};

/** A table that could not be used, and why. */
export type TableError = { error: string };

/** One row of the mapped table, as the Files page lists it. */
export type TableRow = {
  row: number;
  plate: string;
  /** The Sequence ID or the well. */
  name: string;
  issue: "noId" | "noSequence" | "repeat" | "conflict" | "missing" | "unreadable" | null;
  /** The sequences with letters outside the declared alphabet. */
  unreadable: TableSlot[];
  /** The length of each sequence that was read. */
  lengths: Partial<Record<TableSlot, number>>;
  /** The cells of the property columns, in the order they are mapped. */
  values: string[];
};

/** The listed rows, with the `key` of the request they answer. A long table lists its first
 * rows; `total` counts all of them. */
export type TableRows = { key: string; rows: TableRow[]; total: number; absent: TableSlot[] };

/** How the row check of one question ended. `checking` until it has. */
export type TableVerdict = "checking" | "ok" | "conflict" | "empty" | "error";

/** Names the verdict of a finished check. */
export function tableVerdict(check: TableCheck | TableError): TableVerdict {
  if ("error" in check) return "error";
  if (check.conflictingIds.count > 0) return "conflict";
  return check.clones === 0 ? "empty" : "ok";
}

/** The end of a property's exported column name. The same characters as the workflow SDK's
 * `substituteSpecialCharacters`, which makes the real one. */
function propertyToken(name: string): string {
  return name.replace(/[-_,.:; +()!<>[\]}{"\\/$%^#@*&]+/g, "_");
}

/**
 * Table properties whose exported column would have the name of another property's, from
 * the table or from the sheet. Each group names every property involved.
 */
export function propertyCollisions(
  mapping: TableMapping | undefined,
  sheetProperties: readonly string[],
): string[][] {
  const groups = new Map<string, string[]>();
  for (const { column } of mapping?.properties ?? []) {
    const token = propertyToken(column);
    groups.set(token, [...(groups.get(token) ?? []), column]);
  }
  for (const name of sheetProperties)
    groups.get(propertyToken(name))?.push(`${name} (property sheet)`);
  return [...groups.values()].filter((names) => names.length > 1);
}

type TableIssuesData = {
  form?: InputForm;
  traceFiles?: readonly string[];
  tableMapping?: TableMapping;
  tableChecked?: { key: string; verdict: TableVerdict };
  properties?: readonly { name: string }[];
};

/** What keeps a table from running. Empty for every other form. */
export function tableIssues(data: TableIssuesData): string[] {
  const { form, tableMapping: mapping } = data;
  if (form === undefined || !isTableForm(form)) return [];
  const [file, ...others] = data.traceFiles ?? [];
  if (file === undefined) return ["Select a table"];
  if (others.length > 0) return ["Select one table: a run reads a single file"];
  const incomplete = tableMappingIssues(mapping);
  if (incomplete.length > 0) return incomplete;
  const collisions = propertyCollisions(
    mapping,
    (data.properties ?? []).map((p) => p.name),
  );
  if (collisions.length > 0)
    return collisions.map((names) => `Properties with the same column name: ${names.join(", ")}`);
  // A verdict for another question says nothing. No verdict means no window asked for one, as
  // in a block set up by a script. It runs, and the run itself stops at rows that clash.
  const key = tableCheckRequest(file, form, mapping)?.key;
  if (data.tableChecked?.key !== key) return [];
  switch (data.tableChecked?.verdict) {
    case "checking":
      return ["Checking the rows of the table"];
    case "conflict":
      return [
        mapping?.identity.kind === "well"
          ? "The same well is on rows that differ"
          : "The same Sequence ID is on rows that differ",
      ];
    case "empty":
      return ["No row of the table has both an ID and a sequence"];
    case "error":
      return ["The table cannot be read with the selected columns"];
    default:
      return [];
  }
}
