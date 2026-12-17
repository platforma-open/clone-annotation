import type {
  InputForm,
  TableMapping,
  TableRow,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  isAminoAcidForm,
  TABLE_SLOTS,
} from "@platforma-open/milaboratories.clone-annotation.model";

export type RowStatus = { tag: "OK" | "ALERT" | "HOLD"; note?: string };

/**
 * What the run makes of a row. ALERT: the row stops the run or fails in it. HOLD: the row
 * makes no clone of its own. `absent`: the chains no row has, which no row fails for.
 */
export function rowStatus(
  row: TableRow,
  mapping: Pick<TableMapping, "identity" | "chains">,
  form: InputForm,
  absent: readonly TableSlot[],
): RowStatus {
  const id = mapping.identity.kind === "well" ? "well" : "Sequence ID";
  switch (row.issue) {
    case "noId":
      return { tag: "HOLD", note: `Left out: no ${id}` };
    case "noSequence":
      return { tag: "HOLD", note: "Left out: no sequence" };
    case "repeat":
      return { tag: "HOLD", note: "Repeats an earlier row, read once" };
    case "conflict":
      return { tag: "ALERT", note: `Same ${id} as a row that differs` };
  }
  const letters = isAminoAcidForm(form) ? "amino acids" : "nucleotides";
  const missing = TABLE_SLOTS[mapping.chains].filter(
    (slot) =>
      row.lengths[slot] === undefined && !row.unreadable.includes(slot) && !absent.includes(slot),
  );
  const notes = [
    ...row.unreadable.map((slot) => `${NAMES[slot]} has letters that are not ${letters}`),
    ...missing.map((slot) => `No ${slot} chain`),
  ];
  if (notes.length === 0) return { tag: "OK" };
  return { tag: "ALERT", note: notes.join(". ") };
}

const NAMES: Record<TableSlot, string> = {
  heavy: "Heavy chain",
  light: "Light chain",
  single: "Sequence",
};

/** A cell for the grid. A number column sorts as numbers, and a word such as NA in it
 * stands for no value. */
export function cellValue(text: string | undefined, numeric: boolean): string | number | undefined {
  if (text === undefined || text === "") return undefined;
  if (!numeric) return text;
  const n = Number(text);
  return Number.isFinite(n) ? n : undefined;
}
