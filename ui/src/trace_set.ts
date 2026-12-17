import type {
  FastaHeader,
  ImportFileHandle,
  InputForm,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  getFilePathFromHandle,
  isTableForm,
  pathTail,
} from "@platforma-open/milaboratories.clone-annotation.model";
import type { PathPatternMatch } from "@platforma-open/milaboratories.clone-annotation.model";
import { PathPattern } from "@platforma-open/milaboratories.clone-annotation.model";

/** Trace formats Tracy reads. ABIF under its three naming habits, plus SCF. */
export const TRACE_EXTENSIONS = ["ab1", "abi", "ab", "scf"];

/** Nucleotide FASTA, under the names it arrives with. */
export const FASTA_NT_EXTENSIONS = ["fasta", "fa", "fna", "fas"];

/** Amino-acid FASTA. `.faa` names a protein, so a selection of them guesses the
 * amino-acid form directly. `.fasta` is shared with nucleotide and does not. */
export const FASTA_AA_EXTENSIONS = ["faa"];

/** FASTQ, under the names it arrives with. */
export const FASTQ_EXTENSIONS = ["fastq", "fq"];

/** Tables, one clone per row. */
export const TABLE_EXTENSIONS = ["csv", "tsv", "txt", "xlsx"];

/** Every extension the picker offers. The form is guessed from the selection, so
 * the picker is not narrowed to one form up front. `gz` lets a gzipped read
 * through; the reader decompresses it by its magic bytes. */
export const ALL_EXTENSIONS = [
  ...TRACE_EXTENSIONS,
  ...FASTA_NT_EXTENSIONS,
  ...FASTA_AA_EXTENSIONS,
  ...FASTQ_EXTENSIONS,
  ...TABLE_EXTENSIONS,
  "gz",
];

/** A FASTA or FASTQ form that reads one record per file or a combined file. Defined in
 * the model, which also needs it for prerun. */
export { isMultiRecordForm } from "@platforma-open/milaboratories.clone-annotation.model";

/** The form a selection looks like, from the file extensions. One set is one
 * form, so the majority wins and a trace is the default. An extension that nucleotide
 * and amino acid share guesses one of them; the scientist switches in the dropdown, and
 * a table's own columns correct the guess once they are read (`suggestForm`). */
export function guessForm(handles: ImportFileHandle[]): InputForm {
  let guess: InputForm = "trace";
  let most = 0;
  const counts = new Map<InputForm, number>();
  for (const handle of handles) {
    const form = formOf(handle);
    if (form !== undefined) counts.set(form, (counts.get(form) ?? 0) + 1);
  }
  // In the order of the map, so a tie goes to the form listed first.
  for (const form of new Set(FORM_BY_EXTENSION.values())) {
    const count = counts.get(form) ?? 0;
    if (count > most) [guess, most] = [form, count];
  }
  return guess;
}

function formOf(handle: ImportFileHandle): InputForm | undefined {
  // A gzipped read keeps its real extension before a trailing .gz, so the .gz
  // is dropped before the real extension is read.
  let name = getFilePathFromHandle(handle).toLowerCase();
  if (name.endsWith(".gz")) name = name.slice(0, -3);
  return FORM_BY_EXTENSION.get(name.split(".").pop() ?? "");
}

/**
 * The set after a pick, and its form when the pick starts a new one. A table is a set of its
 * own, so it replaces what was there. A folder of reads often holds a sample sheet or a
 * notes file, so beside reads a table file is left out.
 */
export function addToSelection(
  current: readonly ImportFileHandle[],
  form: InputForm,
  picked: ImportFileHandle[],
): { files: ImportFileHandle[]; form?: InputForm } {
  const guess = guessForm(picked);
  const startsNew = current.length === 0 || isTableForm(form) || isTableForm(guess);
  const files = startsNew ? picked : [...new Set([...current, ...picked])];
  return {
    files: isTableForm(guess) ? files : files.filter((h) => !isTableForm(formOf(h))),
    ...(startsNew ? { form: guess } : {}),
  };
}

const FORM_BY_EXTENSION = new Map<string, InputForm>(
  (
    [
      [TRACE_EXTENSIONS, "trace"],
      [FASTA_NT_EXTENSIONS, "fastaNt"],
      [FASTQ_EXTENSIONS, "fastqNt"],
      [FASTA_AA_EXTENSIONS, "fastaAa"],
      [TABLE_EXTENSIONS, "tableAa"],
    ] as const
  ).flatMap(([extensions, form]) => extensions.map((e) => [e, form] as const)),
);

export type SelectedFile = {
  handle: ImportFileHandle;
  /** Full path as the handle reports it. */
  path: string;
  /** Path below the common root, which is what the pattern matches against. For a
   * combined file this is the record header. */
  relativePath: string;
  /** The record's index in its file, for a combined file; absent otherwise. */
  recordIndex?: number;
  match?: PathPatternMatch;
  /** Why the pattern did not match, when it did not. */
  reason?: string;
};

/** Pairs each selected file with what the pattern captured, or nothing if it did not match. */
export function describeSelection(
  handles: ImportFileHandle[],
  pattern: PathPattern | undefined,
): SelectedFile[] {
  const segments = pattern?.segmentCount ?? 1;
  return handles.map((handle) => {
    const path = getFilePathFromHandle(handle);
    const relativePath = pathTail(path, segments);
    const match = pattern?.match(relativePath);
    const reason = pattern && !match ? pattern.explain(relativePath) : undefined;
    return { handle, path, relativePath, match, reason };
  });
}

/** The combined-file records as selected files, matching each on its header, so
 * the files table and pattern checks run per record. */
export function describeCombined(
  headers: FastaHeader[],
  pattern: PathPattern | undefined,
): SelectedFile[] {
  return headers.map((rec) => {
    const match = pattern?.match(rec.header);
    const reason = pattern && !match ? pattern.explain(rec.header) : undefined;
    // The pattern matches the header, so `path` and `relativePath` are the header
    // (the builder and preview show it). The Files table reads the file and index
    // off the handle for its own columns.
    return {
      handle: rec.file,
      path: rec.header,
      relativePath: rec.header,
      recordIndex: rec.index,
      match,
      reason,
    };
  });
}

export type CompiledPattern = { pattern?: PathPattern; error?: string };

export function compilePattern(raw: string): CompiledPattern {
  if (raw.trim() === "") return {};
  try {
    return { pattern: PathPattern.parse(raw) };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}
