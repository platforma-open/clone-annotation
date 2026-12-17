import type {
  InputForm,
  TableChains,
  TableCheck,
  TableColumns,
  TableGenes,
  TableIdentity,
  TableMapping,
  TableRowsFound,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  isAminoAcidForm,
  TABLE_SLOTS,
  tableMappingIssues,
} from "@platforma-open/milaboratories.clone-annotation.model";

/** What the mapping form starts from. */
export function emptyMapping(): TableMapping {
  return {
    identity: { kind: "name" },
    chains: "heavyLight",
    sequences: {},
    properties: [],
  };
}

/** The form the columns speak for, or undefined when they do not tell. */
export function suggestForm(columns: TableColumns): InputForm | undefined {
  if (columns.aminoAcid.length > 0) return "tableAa";
  return columns.nucleotide.length > 0 ? "tableNt" : undefined;
}

/** The columns a form can take a sequence from: those that read as sequences of its alphabet,
 * then the rest, as a column of fragments or with many notes does not read as one. */
export function sequenceColumns(columns: TableColumns, form: InputForm): string[] {
  const found = isAminoAcidForm(form) ? columns.aminoAcid : columns.nucleotide;
  const known = new Set([...found, ...otherAlphabet(columns, form)]);
  return [...found, ...columns.headers.filter((h) => !known.has(h))];
}

/** The columns a gene can be taken from: those that are not an id or a sequence. */
export function geneColumns(columns: TableColumns, mapping: TableMapping): string[] {
  const used = keyColumns(mapping);
  return columns.headers.filter((h) => !used.has(h));
}

/** The columns with no other use yet, which can be carried as properties. */
export function propertyColumns(columns: TableColumns, mapping: TableMapping): string[] {
  const used = usedColumns(mapping);
  return columns.headers.filter((h) => !used.has(h));
}

export function withIdentity(mapping: TableMapping, identity: TableIdentity): TableMapping {
  return tidy({ ...mapping, identity });
}

/** Columns picked for a chain the new choice does not ask for go. */
export function withChains(mapping: TableMapping, chains: TableChains): TableMapping {
  const sequences = Object.fromEntries(
    TABLE_SLOTS[chains].flatMap((s) => (mapping.sequences[s] ? [[s, mapping.sequences[s]]] : [])),
  );
  return tidy({ ...mapping, chains, sequences });
}

/** The column of one gene of a chain, or none. */
export function withGene(
  mapping: TableMapping,
  slot: TableSlot,
  gene: keyof TableGenes,
  column: string | undefined,
): TableMapping {
  const ofSlot = { ...mapping.genes?.[slot], [gene]: column };
  return tidy({ ...mapping, genes: { ...mapping.genes, [slot]: ofSlot } });
}

export function withSequence(
  mapping: TableMapping,
  slot: TableSlot,
  column: string | undefined,
): TableMapping {
  const { [slot]: _, ...others } = mapping.sequences;
  return tidy({ ...mapping, sequences: column ? { ...others, [slot]: column } : others });
}

/** Each property takes the type every value of its column fits. */
export function withProperties(
  mapping: TableMapping,
  picked: readonly string[],
  columns: TableColumns,
): TableMapping {
  return {
    ...mapping,
    properties: picked.map((column) => ({ column, type: columns.types[column] ?? "String" })),
  };
}

/** The mapping under another form: a sequence column of the other alphabet goes, and so do
 * the genes of a nucleotide table, which cannot be mapped. */
export function withForm(
  mapping: TableMapping,
  form: InputForm,
  columns: TableColumns,
): TableMapping {
  const other = otherAlphabet(columns, form);
  const sequences = Object.fromEntries(
    Object.entries(mapping.sequences).filter(([, column]) => !other.includes(column)),
  );
  const genes = isAminoAcidForm(form) ? mapping.genes : undefined;
  return tidy({ ...mapping, sequences, genes });
}

/**
 * What to start from when a file is picked: the mapping already there when the file has
 * all its columns (a corrected copy of the file, or a block made from a template), and an
 * empty one under the form the columns suggest otherwise.
 */
export function startMapping(
  mapping: TableMapping | undefined,
  form: InputForm,
  columns: TableColumns,
): { form: InputForm; mapping: TableMapping } {
  if (mapping !== undefined && fits(mapping, form, columns))
    return {
      form,
      mapping: withProperties(
        mapping,
        mapping.properties.map((p) => p.column),
        columns,
      ),
    };
  return { form: suggestForm(columns) ?? form, mapping: emptyMapping() };
}

export type Notice = { type: "error" | "warn" | "info"; label: string; lines: string[] };

/** What the row check found, for the scientist to read. Empty when every row is fine. */
export function checkNotices(check: TableCheck, mapping: TableMapping, form: InputForm): Notice[] {
  const isWell = mapping.identity.kind === "well";
  const id = isWell ? "well" : "Sequence ID";
  if (check.conflictingIds.count > 0) {
    const { ids, count } = check.conflictingIds;
    return [
      {
        type: "error",
        label: `The same ${id} is on rows that differ`,
        lines: [
          `${listed(ids, count)}. Each ${id} must name one clone. Select another column, or correct the file.`,
        ],
      },
    ];
  }
  if (check.clones === 0)
    return [
      {
        type: "error",
        label: "No clones in this table",
        lines: [`No row has both a ${id} and a sequence. Check the selected columns.`],
      },
    ];

  const letters = isAminoAcidForm(form) ? "amino acids" : "nucleotides";
  const exported = isWell ? "wells" : "sequences";
  const unreadable = found(
    check.unreadable,
    `has a sequence with letters that are not ${letters}. It fails in the results.`,
    `have a sequence with letters that are not ${letters}. They fail in the results.`,
  );
  const others = [
    found(check.noId, `has no ${id}. It is left out.`, `have no ${id}. They are left out.`),
    found(
      check.noSequence,
      "has no sequence. It is left out.",
      "have no sequence. They are left out.",
    ),
    ...(["heavy", "light"] as const).map((side) =>
      check.absent.includes(side)
        ? [`No row has a ${side} chain, so each row is read as a single chain.`]
        : found(
            check.missing[side],
            `has no ${side} chain. It fails with "Missing chain", so it is exported only with all ${exported}.`,
            `have no ${side} chain. They fail with "Missing chain", so they are exported only with all ${exported}.`,
          ),
    ),
    found(
      check.repeats,
      "repeats an earlier row. It is read once.",
      "repeat earlier rows. They are read once.",
    ),
  ].flat();
  return [
    ...(unreadable.length > 0
      ? [{ type: "warn" as const, label: "Sequences that cannot be read", lines: unreadable }]
      : []),
    ...(others.length > 0
      ? [{ type: "info" as const, label: "Rows to know about", lines: others }]
      : []),
  ];
}

// Internals

function otherAlphabet(columns: TableColumns, form: InputForm): string[] {
  return isAminoAcidForm(form) ? columns.nucleotide : columns.aminoAcid;
}

/** The columns a row is read by: its id and its sequences. */
function keyColumns({ identity, sequences }: TableMapping): Set<string> {
  const id =
    identity.kind === "name" ? [identity.column] : [identity.wellColumn, identity.plateColumn];
  return new Set([...id, ...Object.values(sequences)].filter((c) => c !== undefined));
}

function usedColumns(mapping: TableMapping): Set<string> {
  const genes = Object.values(mapping.genes ?? {}).flatMap(({ v, j }) => [v, j]);
  return new Set([...keyColumns(mapping), ...genes.filter((c) => c !== undefined)]);
}

/** Genes of a chain with no sequence column go, as their fields are hidden. A column that
 * became an id or a sequence is no longer a gene, and one with any use is no property. */
function tidy({ genes, ...mapping }: TableMapping): TableMapping {
  const keys = keyColumns(mapping);
  const kept = TABLE_SLOTS[mapping.chains].flatMap((slot) => {
    const { v, j }: TableGenes = (mapping.sequences[slot] && genes?.[slot]) || {};
    const ofSlot: TableGenes = {
      ...(v && !keys.has(v) ? { v } : {}),
      ...(j && !keys.has(j) ? { j } : {}),
    };
    return Object.keys(ofSlot).length > 0 ? [[slot, ofSlot]] : [];
  });
  const tidied: TableMapping = {
    ...mapping,
    ...(kept.length > 0 ? { genes: Object.fromEntries(kept) } : {}),
  };
  const used = usedColumns(tidied);
  return { ...tidied, properties: mapping.properties.filter((p) => !used.has(p.column)) };
}

function fits(mapping: TableMapping, form: InputForm, columns: TableColumns): boolean {
  const named = [...usedColumns(mapping), ...mapping.properties.map((p) => p.column)];
  const other = otherAlphabet(columns, form);
  return (
    tableMappingIssues(mapping).length === 0 &&
    named.every((c) => columns.headers.includes(c)) &&
    !Object.values(mapping.sequences).some((c) => other.includes(c))
  );
}

const SHOWN = 3;

/** `a, b, c and 4 more`: the first few of `count` values. */
function listed(values: readonly (string | number)[], count: number): string {
  const head = values.slice(0, SHOWN);
  const rest = count - head.length;
  return `${head.join(", ")}${rest > 0 ? ` and ${rest} more` : ""}`;
}

/** One line about the rows found, with where they are in the file; none for no rows. */
function found({ count, rows }: TableRowsFound, one: string, many: string): string[] {
  if (count === 0) return [];
  if (count === 1) return [`Row ${listed(rows, 1)} ${one}`];
  return [`${count} rows (${listed(rows, count)}) ${many}`];
}
