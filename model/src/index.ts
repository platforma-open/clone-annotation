import type { GraphMakerState } from "@milaboratories/graph-maker";
import { sequenceViewerPlugin } from "@milaboratories/sequence-viewer/plugin";
import type {
  AxisId,
  ImportFileHandle,
  InferOutputsType,
  PColumnIdAndSpec,
  PFrameHandle,
  PlDataTableModel,
  PlDataTableStateV2,
  PlSelectionModel,
  PTableKey,
  TreeNodeAccessor,
} from "@platforma-sdk/model";
import {
  AccessorColumnsProvider,
  BlockModelV3,
  createPlDataTableStateV2,
  createPlDataTableV3,
  createPlSelectionModel,
  DataModelBuilder,
  getFilePathFromHandle,
  getRawPlatformaInstance,
} from "@platforma-sdk/model";

// The UI depends on this package, not on the SDK directly, so what it needs from
// the SDK travels through here.
export type { AxisId, ImportFileHandle, PlSelectionModel, PTableKey };
export { createPlSelectionModel, getFilePathFromHandle, getRawPlatformaInstance };
export * from "./path_pattern";
export * from "./leads";
export * from "./table_mapping";
import type { Lead, RegionRow } from "./leads";
import { numberableLeads, runLeads, subRegionsOf } from "./leads";
import type { TableCheck, TableColumns, TableError, TableVerdict } from "./table_mapping";
import {
  isAminoAcidForm,
  isTableForm,
  runTableMapping,
  tableCheckRequest,
  tableIssues,
  tableRowsRequest,
} from "./table_mapping";
export type {
  FileShape,
  InputForm,
  Property,
  PropertyType,
  TableChains,
  TableGenes,
  TableIdentity,
  TableMapping,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.kind";
import type { PathPatternMatch } from "./path_pattern";
import { normalizeWell, PathPattern, propertyKey, readEnd } from "./path_pattern";

/** One well of one plate, with how many files back each chain. */
export type Clone = {
  plate: string;
  well: string;
  chains: Record<string, number>;
  fileCount: number;
  /** The clone's identity key: the declared identity fields joined. Properties are matched on it. */
  key?: string;
  /** Values the sheet carried for this well, under the names it used. Absent until a sheet reaches it. */
  properties?: Record<string, string>;
};
import type {
  BlockParams,
  FileShape,
  InputForm,
  Property,
} from "@platforma-open/milaboratories.clone-annotation.kind";
import { kind } from "@platforma-open/milaboratories.clone-annotation.kind";

export const DEFAULT_NAME = "My Dataset";

/**
 * Phred 20 is the conventional Sanger floor — one wrong base in a hundred — so a
 * scientist who would not know what to put here never has to put anything.
 */
export const DEFAULT_QUALITY_THRESHOLD = 20;

/**
 * A nanopore read is dropped when its mean quality is under Q10, the cut-off
 * basecallers apply to "pass" reads, about one wrong base in ten.
 */
export const MANY_READS_QUALITY_THRESHOLD = 10;

/** The quality threshold a form starts with. */
export function defaultQualityThreshold(form: InputForm | undefined): number {
  return isManyReadsForm(form) ? MANY_READS_QUALITY_THRESHOLD : DEFAULT_QUALITY_THRESHOLD;
}

export const NUMBERING_SCHEME_OPTIONS = [
  { label: "IMGT", value: "imgt" },
  { label: "Kabat", value: "kabat" },
  { label: "Chothia", value: "chothia" },
] as const;

export const EXPORT_WELLS_OPTIONS = [
  { label: "Passed wells only", value: "passed" },
  { label: "Passed and Warning", value: "passedAndWarning" },
  { label: "All wells", value: "all" },
] as const;

export const INPUT_FORM_OPTIONS = [
  { label: "Sanger trace (.ab1, .scf)", value: "trace" },
  { label: "FASTA, nucleotide", value: "fastaNt" },
  { label: "FASTA, amino acid", value: "fastaAa" },
  { label: "FASTQ, nucleotide", value: "fastqNt" },
  { label: "FASTQ, nanopore", value: "fastqOnt" },
  { label: "Table, nucleotide", value: "tableNt" },
  { label: "Table, amino acid", value: "tableAa" },
] as const;

export const FILE_SHAPE_OPTIONS = [
  { label: "One sequence per file", value: "perFile" },
  { label: "Multi sequence file", value: "combined" },
  { label: "Many reads per clone", value: "manyReads" },
  { label: "One clone per row", value: "table" },
] as const;

/** How many files the prerun check reads for "One sequence per file" sets. */
export const RECORD_CHECK_SAMPLE_SIZE = 10;

/** Forms whose files hold many reads of one clone, built into consensus sequences. */
export function isManyReadsForm(form: InputForm | undefined): boolean {
  return form === "fastqOnt";
}

/** Forms that read one record per file or many records in one combined file. */
export function isMultiRecordForm(form: InputForm | undefined): boolean {
  return form === "fastaNt" || form === "fastaAa" || form === "fastqNt";
}

/** The file formats a form can be read in. A trace is one file per clone; a nanopore
 * form is many reads of one clone per file, and a table is one clone per row. */
export function fileShapesFor(form: InputForm | undefined): FileShape[] {
  if (isManyReadsForm(form)) return ["manyReads"];
  if (isMultiRecordForm(form)) return ["perFile", "combined"];
  if (isTableForm(form)) return ["table"];
  return ["perFile"];
}

type RecordCheckData = Pick<BlockData, "form" | "fileShape" | "traceFiles" | "recordChecked">;

/** The files the prerun check reads: the first few by path, of a "One sequence per
 * file" FASTA or FASTQ set. Empty for every other set. */
export function recordCheckSample(data: RecordCheckData): ImportFileHandle[] {
  if (!isMultiRecordForm(data.form) || data.fileShape !== "perFile") return [];
  // Compared by code unit, not localeCompare: the model runs in QuickJS and the UI in
  // V8, which order "A1_H" and "A10_H" differently, and both must pick the same files.
  return [...(data.traceFiles ?? [])]
    .map((handle) => ({ handle, path: getFilePathFromHandle(handle) }))
    .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))
    .slice(0, RECORD_CHECK_SAMPLE_SIZE)
    .map((f) => f.handle);
}

/** A record check's key: the files it reads, in order, and whether it reads them as
 * FASTQ. */
export function recordCheckKey(files: readonly string[], fastq: boolean): string {
  return JSON.stringify({ fastq, files });
}

/** The key of the record check the selected files need. A check's result counts only
 * for the files and format it names. Undefined when the selected files need no check. */
export function recordCheckKeyFor(data: RecordCheckData): string | undefined {
  const files = recordCheckSample(data);
  return files.length > 0 ? recordCheckKey(files, data.form === "fastqNt") : undefined;
}

/** Whether Run waits for the record check: the selected files need one and no result
 * for them has reached `data` yet. */
export function recordCheckPending(data: RecordCheckData): boolean {
  const key = recordCheckKeyFor(data);
  return key !== undefined && data.recordChecked !== key;
}

// MiXCR's library holds no light-chain genes for alpaca and spalax, so their labels say so.
export const SPECIES_OPTIONS = [
  { label: "Alpaca (Vicugna pacos), heavy-chain genes only", value: "alpaca" },
  { label: "Atlantic salmon (Salmo salar)", value: "salmon" },
  { label: "Blind mole rat (Spalax galili), heavy-chain genes only", value: "spalax" },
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
] as const;

/** What the reader made of one input file. */
export type TraceRead = {
  /** The path the pattern matched against, which is what the files table shows. */
  path: string;
  /** Bases called, before the quality floor. Absent for a many-reads file. */
  length?: number;
  /** The stretch Mott trimming keeps at the floor. What carries on downstream. Absent
   * for a many-reads file. */
  usableLength?: number;
  /** Mean Phred over that stretch. Absent where the form carried no quality. */
  meanQuality?: number;
  kept: boolean;
  /** Bases Mott trimming cut from the start and the end. Absent for a form that
   * carries no quality, which is not trimmed. */
  trimmed?: [number, number];
  /** Many-reads forms (nanopore): the file's reads, those that went into a
   * consensus, every other read counted by why it was dropped, and the chain loci
   * its reads align to. */
  reads?: number;
  counted?: number;
  dropped?: Record<string, number>;
  chains?: string[];
  /** Many-reads forms: the median length of the file's reads. Its mean quality is
   * `meanQuality`, over all reads. */
  medianLength?: number;
  /** Many-reads forms: the mean quality of the reads that went into a consensus. */
  usedMeanQuality?: number;
};

/** A trace that produced nothing usable, and why. */
export type SetAsideTrace = { path: string; reason: string };

/** Where a sequence's bases came from. `none` means no read survived. */
export type SequenceSource = "merged" | "forward" | "reverse" | "consensus" | "none";

/** One plate, well and chain, as one sequence. */
export type Sequence = {
  id: string;
  plate: string;
  well: string;
  chain: string;
  source: SequenceSource;
  /** The files behind it, by the path the table shows. */
  reads: string[];
  /** Reads of an end another read already held. They are counted, never used. */
  extraReads: number;
  length?: number;
  meanQuality?: number;
  /**
   * Which scale `meanQuality` is on. Tracy recomputes a consensus on its own,
   * topping out near Q26, while a single read carries the instrument's, which
   * reaches Q60. The two do not compare, so the scale travels with the number.
   */
  qualityScale?: "consensus" | "read";
  /** Positions where the two reads disagreed. Only a merged sequence has one. */
  mismatches?: number | null;
  /** Why the sequence is not merged. */
  reason?: string;
};

/** The whole numbered domain and the seven regions, in order along it. */
export const FEATURES = ["VDJRegion", "FR1", "CDR1", "FR2", "CDR2", "FR3", "CDR3", "FR4"] as const;
export type Feature = (typeof FEATURES)[number];

/** What the two annotators made of one sequence. */
export type Annotation = {
  id: string;
  plate: string;
  well: string;
  /** The chain the file name asserted. */
  declaredChain: string;
  /** A many-reads set: the side ("heavy" or "light") the file name gives. */
  namedSide?: string;
  /** Which of the six reading frames turned out to be the variable domain. */
  frame?: number;
  /** What holds this pair's two chains together. */
  pairKey?: string;
  pairStatus?: "Paired" | "Single domain" | "Unpaired" | "Ambiguous" | "No sequence";
  /** The other chain of the same pair, by its key. */
  pairedWith?: string;
  /** The name says one chain and the sequence reads as another. */
  chainMismatch?: boolean;
  /** The chain class ANARCI recognised, from the sequence rather than the label. */
  observedChain?: string;
  /** Amino acids per feature, under the scheme the scientist chose. */
  aa?: Record<Feature, string>;
  /**
   * The same stretches as nucleotide. Derived from the codons behind the very
   * residues ANARCI numbered, so the two alphabets always describe the same
   * span.
   */
  nt?: Record<Feature, string>;
  status: "Annotated" | "Failed";
  vGene?: string;
  dGene?: string;
  jGene?: string;
  /** The same genes with their allele, for example IGHV3-23*01. */
  vHit?: string;
  dHit?: string;
  jHit?: string;
  /** The chain MiXCR called. Absent where no germline library covers the material. */
  mixcrChains?: string;
  vAlignment?: string;
  /** The numbered domain reaches FR4. */
  domainComplete?: boolean;
  /** The first region holding a stop codon; empty where there is none. */
  stopRegion?: string;
  /** Empty where the domain stops short and no stop codon says otherwise. */
  productive?: "yes" | "no" | "";
  /** CDR3 positions with a second peak in every read covering it. Absent where nothing was assessed. */
  mixedPositions?: number;
  /** Keeps a well's heavy and light sequences apart when the file names give no chain. */
  sideTag?: string;
  /** A many-reads side: why the calling stage made no call; empty when it called. */
  callReasons?: string[];
  /** A many-reads side: MiXCR's frame verdict; empty where it could not judge. */
  frameshift?: "yes" | "no" | "";
  /** A many-reads side: every consensus entry, after the merge, for the side panel. */
  consensusList?: ConsensusEntry[];
};

/** What the side panel reads of one many-reads sequence. */
export type SequenceConsensuses = Pick<
  Annotation,
  | "id"
  | "plate"
  | "well"
  | "declaredChain"
  | "sideTag"
  | "namedSide"
  | "callReasons"
  | "consensusList"
>;

/**
 * One consensus entry of a many-reads well: consensuses with the same V gene, J gene
 * and CDR3 nucleotides, merged. `Main` is the one the sequence row shows.
 */
export type ConsensusEntry = {
  type: "Main" | "Other";
  /** The locus of the consensus the entry shows, for example IGK. */
  chain: string;
  side: "heavy" | "light" | "";
  vGene: string;
  jGene: string;
  cdr3Aa: string;
  reads: number;
  /** The entry's reads out of its side's counted reads. */
  share: number | null;
  productive: "yes" | "no";
  frameshift: "yes" | "no" | "";
  regionStatus: string;
  /** Consensuses merged into the entry. */
  consensuses: number;
  /** Other wells whose call is this entry. */
  alsoCalledIn: string[];
  /** Other wells that list this entry without calling it. */
  alsoPresentIn: string[];
  /** A consensus of the other chain in a chain-named file, not the well's other file's main one. */
  otherChain?: boolean;
  /** The main consensus of the well's other file, leaking into this chain-named file. */
  partnerChain?: boolean;
};

export type WellVerdict = "Passed" | "Warning" | "Failed";

/** How one well came out, from its worst chain. */
export type WellQc = {
  plate: string;
  well: string;
  verdict: WellVerdict;
  /** The first of `reasons`; "Passed" for a well with none. */
  reason: string;
  /** Every reason that applies, failures first, in priority order. */
  reasons: string[];
  /** The reasons that make a well fail. */
  failedReasons: string[];
  /** The reasons that give a well a warning. */
  warningReasons: string[];
};

/** The plate table's numbers, for the whole set. */
export type QcTotal = {
  plates: number;
  wells: number;
  passed: number;
  passedShare: number;
  heavyPassed: number;
  lightPassed: number;
  warning: number;
  failed: number;
  usableReadsShare: number;
  mergedShare: number;
  mainProblem: string;
  /** Distinct across plates, so not the sum of the plate rows. */
  uniqueAntibodies: number;
  /** Repeats across the whole set, so not an average of the plate rows. */
  redundantShare: number;
  /** Many-reads sets (nanopore) only: reads used in a kept consensus, out of all reads. */
  keptReadsShare?: number;
  /** Many-reads sets: wells where a side has more than one consensus. */
  multiConsensusWells?: number;
  /** Many-reads sets: every read of the set, before any is dropped. */
  totalReads?: number;
  meanReadQuality?: number | null;
  medianReadLength?: number | null;
};

/** The lists with an entry per sequence or well are absent for a table, which can be long. */
export type AnnotationReport = {
  scheme: string;
  /** Sequences ANARCI could not number. They are not failed, only undescribed. */
  notNumbered?: string[];
  /** Sequences no germline reference reached. Everything else about them stands. */
  notAligned?: string[];
  /** Whether the set holds pairs to make. A single-domain or one-chain set does not. */
  paired?: boolean;
  /** The sides any sequence reads as. The tables carry columns only for these. */
  sides?: ("heavy" | "light")[];
  /** Sequences held to no partner, rather than paired by guess. */
  unpaired?: string[];
  /** Sequences whose file name asserts one chain and whose bases read as another. */
  chainMismatch?: string[];
  /** What the collapse did, stated rather than left to be counted off the table. */
  collapse?: { pairsIn?: number; clonesOut?: number };
  wells?: WellQc[];
  total?: QcTotal;
  /** Every reason a well can have, in priority order, with what it means. */
  reasonHelp?: ReasonHelp[];
};

export type ReasonHelp = { label: string; verdict: WellVerdict; help: string };

export type TraceReport = {
  reads: TraceRead[];
  setAside: SetAsideTrace[];
  sequences: Sequence[];
};

/**
 * Every raw read behind each sequence and clone, for the raw-trace view. Paths are
 * the ones the Files table shows; the UI maps each to its uploaded file. Keyed as
 * the tables are, so a table selection resolves straight to its reads.
 */
/**
 * How a sheet's columns are read. Stated by the scientist rather than guessed
 * from the headers, on the same terms as the name pattern.
 */
export type PropertyMapping = {
  /** Column holding the plate, where the sheet covers more than one. */
  plateColumn?: string;
  /** Column holding the well. */
  wellColumn: string;
  /** Columns to carry as properties, each keeping the name it arrived under. */
  propertyColumns: string[];
};

/** The three tables the Results page holds, one per tab. */
export type ResultsTab = "sequences" | "pairs" | "clones";

/** The Plate View page's two views, one per tab. */
export type QcTab = "plateMap" | "metrics";

/** The two read quality charts, one per tab. */
export type ReadsTab = "quality" | "length";

/** A single record of a combined FASTA, as the backend extracted its header. */
export type FastaHeader = {
  /** The combined file the record sits in. */
  file: ImportFileHandle;
  /** The record's position in the file, zero-based. */
  index: number;
  /** The record id: the first whitespace-separated token of the header, with no
   * leading `>`. Anything after the first space is dropped. */
  header: string;
};

export type BlockData = BlockParams & {
  /** What the scientist calls this set. */
  name: string;
  /** Leads to compare every clone to. Empty: germline annotation only. */
  leads: Lead[];
  /**
   * Whether ANARCI finds each reference's region borders. Off: each reference part
   * carries its own region table (`Lead.regions`).
   */
  autoDetectRegions: boolean;
  /** Every file the scientist selected, before the name pattern is applied. A table
   * form has one. */
  traceFiles: ImportFileHandle[];
  /** Whether the set is many one-record files, one file of many records, many reads
   * of one clone per file, or one table. */
  fileShape?: FileShape;
  /** The key of the last record check that finished for the selected files. Copied
   * from the check's output by the UI (`app.ts`): args sees only `data`, and Run
   * waits for it. */
  recordChecked?: string;
  /** The row check the dialog last asked for, and how it ended. Written by the UI, the
   * result copied from the check's output (`app.ts`): the Run gate sees only `data`.
   * It counts only for the `key` it carries. */
  tableChecked?: { key: string; verdict: TableVerdict };
  /** Records of the combined file(s), read once by the backend. The clone key is
   * matched from each header, so the UI never reads the files itself. */
  fastaHeaders?: FastaHeader[];
  /** Set once the picker has been offered, so it is not reopened on every visit. */
  suggestedImport?: boolean;
  /** A sheet of measurements, one row per well. Parsed in the UI, as samples-and-data does. */
  propertyFile?: ImportFileHandle;
  /** Which of the sheet's columns identify the well, and which are properties. */
  propertyMapping?: PropertyMapping;
  /** The mapped result. What travels to the workflow, not the file. */
  properties: Property[];
  /** Which columns the sequence table shows, how it is sorted and filtered. */
  sequenceTableState: PlDataTableStateV2;
  /** The same, for the pair table. */
  pairTableState: PlDataTableStateV2;
  /** The same, for the clone table. */
  cloneTableState: PlDataTableStateV2;
  /** Which of the three result tables is open. */
  resultsTab?: ResultsTab;
  /** The same as the other tables' state, for the QC plate table. */
  plateTableState: PlDataTableStateV2;
  /** Which Plate View tab is open. */
  qcTab?: QcTab;
  /** Which read quality chart is open. */
  readsTab?: ReadsTab;
  /** Bins, axes and title of the mean quality chart. */
  readQualityGraph: GraphMakerState;
  /** The same, for the trimmed length chart. */
  readLengthGraph: GraphMakerState;
  /** The same, for the plate map on the Plate View page. */
  plateMapGraph: GraphMakerState;
};

function histogram(title: string): GraphMakerState {
  return {
    title,
    template: "bins",
    currentTab: null,
    // Left unset, the bars render as outlines only.
    layersSettings: { bins: { fillColor: "#99e099" } },
    axesSettings: {
      axisY: { axisLabelsAngle: 0, scale: "linear" },
      other: { binsCount: 30 },
    },
  };
}

const READ_QUALITY = "pl7.app/vdj/qc/read/meanQuality";
const PLATE_MAP_VERDICT = "pl7.app/vdj/plateMap/verdict";
const READ_LENGTH = "pl7.app/vdj/qc/read/usableLength";
const READ_PLATE = "pl7.app/vdj/qc/read/plate";
// Only a many-reads set (nanopore) has it: its charts can be split by well.
const READ_WELL = "pl7.app/vdj/qc/read/well";

function readColumn(acc: TreeNodeAccessor | undefined, name: string) {
  return acc?.getPColumns()?.find((c) => c.spec.name === name);
}

function splitSegments(path: string): string[] {
  return path.split(/[\\/]/).filter((s) => s !== "");
}

/** The last `segments` segments of a path, which is what the pattern matches. */
export function pathTail(path: string, segments: number): string {
  const seg = splitSegments(path);
  return seg.slice(Math.max(0, seg.length - segments)).join("/");
}

function parsePattern(pattern: string | undefined): PathPattern | undefined {
  if (!pattern || pattern.trim() === "") return undefined;
  try {
    return PathPattern.parse(pattern);
  } catch {
    return undefined;
  }
}

/**
 * Each trace with the fields its path gave, or no fields if the pattern missed it.
 * The pattern is matched here and only here: defaults and the agreement between
 * two copies of a field are not something a regex says, and the workflow's regexp
 * panics on a group an absent `[ ]` section left out.
 */
function fieldsFromMatch(m: PathPatternMatch, tagNames: string[]) {
  return {
    plate: m.plate?.value ?? "",
    // Option A: a header name has no well, so the name rides the well slot and the
    // whole plate/well pipeline works unchanged. It shows as "Well" until B
    // relabels it. A real well is used as it stands.
    well: m.well ? normalizeWell(m.well.value) : (m.name?.value ?? ""),
    name: m.name?.value ?? "",
    chain: m.chain?.value ?? "",
    // forward or reverse; a value neither end claims goes on as written.
    direction: m.direction ? (readEnd(m.direction.value) ?? m.direction.value) : "",
    // Tags are carried through as annotation, keyed under their declared names.
    tags: Object.fromEntries(tagNames.map((t) => [t, m.tags?.[t]?.value ?? ""])),
  };
}

/** How a set's clones are identified. */
export type IdentityInfo = {
  /** By a name rather than a well: no plate geometry, and labelled "Sequence ID". */
  isName: boolean;
  /** The plate is part of the identity. */
  hasPlate: boolean;
};

/** How a set's clones are identified: from the table's mapping, or from the name pattern. */
export function identityInfo(
  data: Pick<BlockData, "form" | "namePattern" | "tableMapping">,
): IdentityInfo {
  if (isTableForm(data.form)) {
    const identity = data.tableMapping?.identity;
    return {
      isName: identity?.kind !== "well",
      hasPlate: identity?.kind === "well" && !!identity.plateColumn,
    };
  }
  const pattern = parsePattern(data.namePattern);
  return { isName: pattern?.identityIsName ?? false, hasPlate: pattern?.hasPlate ?? false };
}

type TraceWithFields = {
  handle: ImportFileHandle;
  path: string;
  recordIndex?: number;
  fields: ReturnType<typeof fieldsFromMatch> | undefined;
};

/** The last segment of a path: the file's own name. */
export function basename(path: string): string {
  const segs = path.split(/[\\/]/).filter((s) => s !== "");
  return segs[segs.length - 1] ?? path;
}

/** The file's own name, which groups a combined set's records when the header
 * gives no plate. */
function fileLabel(handle: ImportFileHandle): string {
  return basename(getFilePathFromHandle(handle));
}

/**
 * A label that singles each file out, for grouping a combined set's records by
 * their file. The basename reads well and is used where it is unique; two files
 * sharing a basename fall back to their full path, so records are never merged
 * across different files.
 */
function fileGroupLabels(handles: ImportFileHandle[]): Map<ImportFileHandle, string> {
  const distinct = [...new Set(handles)];
  const baseCount = new Map<string, number>();
  for (const h of distinct) baseCount.set(fileLabel(h), (baseCount.get(fileLabel(h)) ?? 0) + 1);
  const labels = new Map<ImportFileHandle, string>();
  for (const h of distinct) {
    const base = fileLabel(h);
    labels.set(h, (baseCount.get(base) ?? 0) > 1 ? getFilePathFromHandle(h) : base);
  }
  return labels;
}

function tracesWithFields(data: BlockData, pattern: PathPattern | undefined): TraceWithFields[] {
  // The backend reads a table's rows, so the args carry none of them.
  if (isTableForm(data.form)) return [];
  const tagNames = pattern?.tags ?? [];
  // Combined file: one trace per record, identity matched from the record header
  // the backend extracted. The UI never reads the files.
  if ((data.fileShape ?? "perFile") === "combined") {
    // With no plate token the records group by their source file, so the QC
    // summary has one row per file rather than one "No plate" row.
    const groupByFile = !pattern?.hasPlate;
    const fileLabels = fileGroupLabels((data.fastaHeaders ?? []).map((rec) => rec.file));
    return (data.fastaHeaders ?? []).map((rec) => {
      const m = pattern?.match(rec.header);
      const fields = m ? fieldsFromMatch(m, tagNames) : undefined;
      if (fields && groupByFile) fields.plate = fileLabels.get(rec.file) ?? fileLabel(rec.file);
      return {
        handle: rec.file,
        // The file, shared by all its records; the record's identity is in fields.
        path: getFilePathFromHandle(rec.file),
        recordIndex: rec.index,
        fields,
      };
    });
  }
  // Per-file: one trace per file, identity from the path.
  const segments = pattern?.segmentCount ?? 1;
  return (data.traceFiles ?? []).map((handle) => {
    const path = pathTail(getFilePathFromHandle(handle), segments);
    const m = pattern?.match(path);
    return { handle, path, fields: m ? fieldsFromMatch(m, tagNames) : undefined };
  });
}

/**
 * The identity fields that make the clone key, in order. A header name rides the
 * well slot (option A, see `fieldsFromMatch`). The plate joins the key only when
 * the files carry a real plate, so the key matches `propertyKey`: a set with no
 * plate (a name set, or a plateless well set) keys on the id alone.
 */
function identityFields(identity: IdentityInfo): string[] {
  return identity.hasPlate ? ["plate", "well"] : ["well"];
}

function declaredFields(data: BlockData, pattern: PathPattern | undefined) {
  if (isTableForm(data.form)) {
    return {
      plate: identityInfo(data).hasPlate,
      chain: data.tableMapping !== undefined && data.tableMapping.chains !== "detect",
      direction: false,
    };
  }
  return (
    pattern && {
      plate: pattern.hasPlate,
      chain: pattern.hasChain,
      direction: pattern.hasDirection,
    }
  );
}

/**
 * Each pattern tag as a property: the value the file name carried, keyed on the
 * same key the sheet uses. Carried as annotation only; it does not identify the
 * clone (that is the identity picker's job, later). Kept apart from the sheet
 * properties so the sheet-join QC still reflects the sheet alone.
 */
function tagProperties(
  traces: ReturnType<typeof tracesWithFields>,
  pattern: PathPattern | undefined,
): Property[] {
  const names = pattern?.tags ?? [];
  // The same key the sheet and the Files-table preview use, via one definition.
  const identityIsName = pattern?.identityIsName ?? false;
  const plateInKey = pattern?.hasPlate ?? false;
  return names.map((name) => {
    const values: Record<string, string> = {};
    for (const t of traces) {
      const v = t.fields ? t.fields.tags[name] : undefined;
      if (v === undefined || v === "" || !t.fields) continue;
      values[propertyKey(t.fields.plate, t.fields.well, identityIsName, plateInKey)] = v;
    }
    return { name, type: "String", values };
  });
}

/** The table part of the prerun args: the file, and what is asked of its rows once mapped. */
function tablePrerunArgs(data: BlockData) {
  const [file, ...others] = data.traceFiles ?? [];
  if (data.form === undefined || !isTableForm(data.form)) return {};
  // A run reads one table, so nothing uploads until there is one.
  if (file === undefined || others.length > 0) return {};
  return {
    table: {
      file,
      check: tableCheckRequest(file, data.form, data.tableMapping),
      rows: tableRowsRequest(file, data.form, data.tableMapping),
    },
  };
}

/** The table part of the run args: the file and what its columns mean. */
function tableArgs(data: BlockData) {
  const file = data.traceFiles?.[0];
  if (data.form === undefined || !isTableForm(data.form) || file === undefined) return {};
  return {
    table: {
      file,
      // Stands for the plate in a table with no plate column.
      name: fileLabel(file),
      mapping: data.tableMapping && runTableMapping(data.form, data.tableMapping),
    },
  };
}

/**
 * The reference part of the run args. mitool compares nucleotides, so an amino-acid
 * set gets no reference calls. With auto-detection off each part carries its region
 * table, and the sub-regions named in them become clone columns.
 */
function referenceArgs(data: BlockData) {
  if (isAminoAcidForm(data.form)) return { leads: [], subRegions: [] };
  const manual = data.autoDetectRegions === false;
  const leads = runLeads(data.leads, manual);
  return {
    leads,
    autoDetectRegions: !manual,
    subRegions: manual ? subRegionsOf(leads) : [],
  };
}

/** The field exists only once the block has run on a set that holds files. */
const TRACE_REPORT = { field: "traceReport", allowPermanentAbsence: true } as const;
const ANNOTATION = { field: "annotation", allowPermanentAbsence: true } as const;

const dataModel = new DataModelBuilder({ kind })
  .from<BlockData>("v1")
  // v1 -> v2: the plate map's title went from "Plate Map" to empty (see the default
  // below). The page never lets it be edited, so every v1 block holds the old default.
  .migrate<BlockData>("v2", (prev) => ({
    ...prev,
    plateMapGraph: { ...prev.plateMapGraph, title: "" },
  }))
  // v2 -> v3: multi-format support. Every existing set is a trace set, so the
  // reader is fixed to "trace" and the whole flow reads exactly as before.
  .migrate<BlockData>("v3", (prev) => ({
    ...prev,
    form: prev.form ?? "trace",
  }))
  .migrate<BlockData>("v4", (prev) => ({
    ...prev,
    leads: prev.leads ?? [],
    autoDetectRegions: prev.autoDetectRegions ?? true,
  }))
  // v4 -> v5: the plate map keeps every well of the plate
  // when the value shown is missing for some wells (a well with no file, or no chain on
  // that side), as the verdict always does; without it the heatmap draws only the wells
  // that have a value. The read-length chart's default title became neutral, since a
  // nanopore read's length is the whole read; a title the user changed is kept.
  .migrate<BlockData>("v5", (prev) => ({
    ...prev,
    plateMapGraph: {
      ...prev.plateMapGraph,
      layersSettings: {
        ...prev.plateMapGraph.layersSettings,
        heatmap: {
          ...prev.plateMapGraph.layersSettings?.heatmap,
          showEmptyRows: prev.plateMapGraph.layersSettings?.heatmap?.showEmptyRows ?? true,
          showEmptyColumns: prev.plateMapGraph.layersSettings?.heatmap?.showEmptyColumns ?? true,
        },
      },
    },
    readLengthGraph:
      prev.readLengthGraph?.title === "Trimmed Length per Read"
        ? { ...prev.readLengthGraph, title: "Length per Read" }
        : prev.readLengthGraph,
  }))
  .init(({ params }) => ({
    name: DEFAULT_NAME,
    leads: [],
    autoDetectRegions: true,
    traceFiles: [],
    properties: [],
    sequenceTableState: createPlDataTableStateV2(),
    pairTableState: createPlDataTableStateV2(),
    cloneTableState: createPlDataTableStateV2(),
    plateTableState: createPlDataTableStateV2(),
    readQualityGraph: histogram("Mean Quality per Read"),
    // Neutral, so it fits every input type: the axis says which length (trimmed for a
    // Sanger trace, the whole read for nanopore).
    readLengthGraph: histogram("Length per Read"),
    plateMapGraph: {
      // Empty, not hidden: the tab already names the map. Hiding graph-maker's title row
      // instead moves its chart loader up while the overlay loader stays put, so the two
      // draw as two offset charts during loading.
      title: "",
      template: "heatmap",
      currentTab: null,
      // A well shows its own value: the heatmap's default z-scores each row and
      // draws a missing value as 0, which reads as a measurement. Empty rows and
      // columns stay, so a value missing in some wells does not shrink the plate.
      layersSettings: {
        heatmap: {
          NAValueAs: null,
          normalizationDirection: null,
          showEmptyRows: true,
          showEmptyColumns: true,
        },
      },
      // Row letters and column numbers explain themselves. In "auto" mode the heatmap
      // keeps 72px above the plot for a title even when it has none to show.
      axesSettings: {
        title: { mode: "hidden" },
        axisX: { titleMode: "hidden", axisLabelsAngle: 0 },
        axisY: { titleMode: "hidden" },
      },
    },
    form: "trace",
    qualityThreshold: DEFAULT_QUALITY_THRESHOLD,
    numberingScheme: "imgt",
    species: "hsa",
    exportWells: "passed",
    ...(params ?? {}),
  }));

const sequenceViewer = sequenceViewerPlugin.create({ pluginId: "sequenceViewer" });

export const platforma = BlockModelV3.create({ dataModel, kind })
  /**
   * The viewer reads the variants this block exports, from its own outputs, and nothing
   * else: the result pool holds the same columns under other ids, and discovering them
   * would put every clone in twice. The reads are one `.ab1` per variant and chain.
   */
  .plugin(sequenceViewer, {
    anchorColumns: (ctx) => {
      const columns = ctx.outputs
        ?.resolve({ field: "variants", allowPermanentAbsence: true })
        ?.getPColumns()
        ?.filter((c) => c.spec.axesSpec.length === 1);
      return columns && { columns, isFinal: true };
    },
    sources: () => [],
    traceFiles: (ctx) => {
      const columns = ctx.outputs
        ?.resolve({ field: "traceFiles", allowPermanentAbsence: true })
        ?.getPColumns();
      return columns && { columns, isFinal: true };
    },
  })

  // Each trace arrives with the path the pattern is matched against, computed
  // here so the path rule exists once rather than in both TypeScript and Tengo.
  .prerunArgs((data) => ({
    propertyFile: data.propertyFile,
    fileShape: isTableForm(data.form) ? "table" : data.fileShape,
    // The header extractor reads @-lines for FASTQ, >-lines otherwise.
    form: data.form ?? "trace",
    // Only the combined shape needs its files in prerun (to read headers). The
    // per-file shape keeps its many files in the main run.
    traceFiles:
      !isTableForm(data.form) && data.fileShape === "combined" ? (data.traceFiles ?? []) : [],
    // A few files of a "One sequence per file" set, checked for a second record
    // before Run. Only these upload ahead of the run.
    recordCheckFiles: recordCheckSample(data),
    // Numbered here so the region tables can start from ANARCI's borders. Only the
    // sequences matter, so editing a table does not renumber.
    references: isAminoAcidForm(data.form) ? [] : numberableLeads(data.leads),
    numberingScheme: data.numberingScheme ?? "imgt",
    ...tablePrerunArgs(data),
  }))

  .args((data) => {
    // Run waits for the record check, whose files may still be uploading on a slow
    // connection. Throwing keeps Run off.
    if (recordCheckPending(data)) throw new Error("Checking the input files");
    // A table's columns are mapped, so a pattern left from an earlier set says nothing.
    const isTable = isTableForm(data.form);
    const namePattern = isTable ? undefined : data.namePattern;
    const pattern = parsePattern(namePattern);
    const traces = tracesWithFields(data, pattern);
    const identity = identityInfo(data);
    return {
      name: data.name,
      form: data.form ?? "trace",
      fileShape: isTable ? "table" : (data.fileShape ?? "perFile"),
      identity: identityFields(identity),
      // The identity is a name (not a well) when the pattern declares a name and
      // no well. The tables then label it "Name" instead of "Well" (option B).
      identityIsName: identity.isName,
      traces,
      properties: data.properties,
      // Tags from the name pattern, carried as annotation beside the sheet's.
      tagProperties: tagProperties(traces, pattern),
      namePattern,
      declaredFields: declaredFields(data, pattern),
      qualityThreshold: data.qualityThreshold,
      numberingScheme: data.numberingScheme,
      species: data.species,
      exportWells: data.exportWells,
      ...referenceArgs(data),
      ...tableArgs(data),
    };
  })
  .argsIssues(({ data }) =>
    tableIssues(data).map((message) => ({ severity: "error" as const, message })),
  )

  // Reads from the main run, not prerun, so nothing uploads until the block is
  // run. getImportProgress() is the side effect that starts each transfer, and
  // `isActive` makes the lambda run with nothing subscribed to it.
  .output(
    "traceImports",
    (ctx) =>
      Object.fromEntries(
        ctx.outputs
          ?.resolve({ field: "fileImports", assertFieldType: "Input" })
          ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getImportProgress()], {
            skipUnresolved: true,
          }) ?? [],
      ),
    { isActive: true },
  )

  // Each uploaded read as a downloadable blob handle, keyed by its import handle, so
  // the UI can fetch the raw .ab1 bytes and draw the untrimmed chromatogram. These are
  // the exported blobs (`traceBlobs`), not `fileImports`, which holds the import index.
  // Reads upload in the main run, so a handle appears here only once the block has run.
  // A project last run before this field existed has no `traceBlobs`, so its absence
  // is normal, not an error.
  .output("traceContent", (ctx) =>
    Object.fromEntries(
      ctx.outputs
        ?.resolve({ field: "traceBlobs", assertFieldType: "Input", allowPermanentAbsence: true })
        ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getFileHandle()], {
          skipUnresolved: true,
        }) ?? [],
    ),
  )

  // Drives the sheet's upload and lets the UI read its bytes to offer the columns.
  // The field exists only once a sheet has been picked, so its absence is normal.
  .output(
    "propertyFileImports",
    (ctx) =>
      Object.fromEntries(
        ctx.prerun
          ?.resolve({
            field: "propertyFileImports",
            assertFieldType: "Input",
            allowPermanentAbsence: true,
          })
          ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getImportProgress()], {
            skipUnresolved: true,
          }) ?? [],
      ),
    { isActive: true },
  )

  .output("propertyFileContent", (ctx) =>
    ctx.prerun
      ?.resolve({ field: "propertyFile", assertFieldType: "Input", allowPermanentAbsence: true })
      ?.getFileHandle(),
  )

  // Drives the combined-FASTA upload in prerun. On a remote backend the header
  // read blocks until the files reach the server, and getImportProgress() with
  // isActive is what starts each transfer. The progress values are not shown.
  .output(
    "fastaFileImports",
    (ctx) =>
      Object.fromEntries(
        ctx.prerun
          ?.resolve({
            field: "fastaFileImports",
            assertFieldType: "Input",
            allowPermanentAbsence: true,
          })
          ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getImportProgress()], {
            skipUnresolved: true,
          }) ?? [],
      ),
    { isActive: true },
  )

  // The record headers of a combined FASTA, one list per file, extracted cheaply
  // in prerun. The UI matches them with the pattern; it never reads the files.
  .output("fastaFileHeaders", (ctx) =>
    ctx.prerun
      ?.resolve({ field: "fastaFileHeaders", allowPermanentAbsence: true })
      ?.getDataAsJsonOrUndefined<string[][]>(),
  )

  // Drives the upload of the files the record check reads in prerun. On a remote
  // backend the check waits until they reach the server. A file that can't be
  // uploaded (moved, deleted or changed after it was picked) fails this output; the
  // page shows that error (`MainPage.vue`).
  .output(
    "recordCheckImports",
    (ctx) =>
      Object.fromEntries(
        ctx.prerun
          ?.resolve({
            field: "recordCheckImports",
            assertFieldType: "Input",
            allowPermanentAbsence: true,
          })
          ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getImportProgress()], {
            skipUnresolved: true,
          }) ?? [],
      ),
    { isActive: true },
  )

  /** The record check of a "One sequence per file" set: the key of the files and format
   * it read and the name of the first file holding more than one record, if any.
   * Undefined while the first check runs; during a later one, the earlier result. */
  .output("recordCheck", (ctx) => {
    const result = ctx.prerun
      ?.resolve({ field: "recordCheck", allowPermanentAbsence: true })
      ?.getDataAsJsonOrUndefined<{ file: string | null; checked: string[]; fastq: boolean }>();
    if (result === undefined) return undefined;
    const { checked, fastq } = result;
    return {
      key: recordCheckKey(checked, fastq),
      file: result.file
        ? basename(getFilePathFromHandle(result.file as ImportFileHandle))
        : undefined,
    };
  })

  // Drives the table's upload in prerun. A file that can't be uploaded fails this output.
  .output(
    "tableImports",
    (ctx) =>
      Object.fromEntries(
        ctx.prerun
          ?.resolve({
            field: "tableImports",
            assertFieldType: "Input",
            allowPermanentAbsence: true,
          })
          ?.mapFields((handle, acc) => [handle as ImportFileHandle, acc.getImportProgress()], {
            skipUnresolved: true,
          }) ?? [],
      ),
    { isActive: true },
  )

  /** The table prerun reads. Outputs and their errors stay from an earlier table until prerun
   * answers for the next one, and an error names no file. */
  .output(
    "tableFile",
    (ctx) =>
      ctx.prerun
        ?.resolve({ field: "tableImports", assertFieldType: "Input", allowPermanentAbsence: true })
        ?.listInputFields()[0] as ImportFileHandle | undefined,
  )

  /** The table's columns, or why it cannot be read, with the file they are from: after
   * another file is picked, the earlier file's columns stay here until prerun answers. */
  .output("tableColumns", (ctx) => {
    const file = ctx.prerun
      ?.resolve({ field: "tableImports", assertFieldType: "Input", allowPermanentAbsence: true })
      ?.listInputFields()[0];
    const columns = ctx.prerun
      ?.resolve({ field: "tableColumns", allowPermanentAbsence: true })
      ?.getDataAsJsonOrUndefined<TableColumns | TableError>();
    return file === undefined || columns === undefined
      ? undefined
      : { file: file as ImportFileHandle, ...columns };
  })

  /** What the mapping makes of the rows. It counts only for the `key` it carries, which
   * is the `key` of `tableCheckRequest`. */
  .output("tableCheck", (ctx) =>
    ctx.prerun
      ?.resolve({ field: "tableCheck", allowPermanentAbsence: true })
      ?.getDataAsJsonOrUndefined<(TableCheck | TableError) & { key: string }>(),
  )

  /** The mapped rows (`TableRows`, JSON), for the Files page. */
  .output("tableRows", (ctx) =>
    ctx.prerun
      ?.resolve({ field: "tableRows", assertFieldType: "Input", allowPermanentAbsence: true })
      ?.getFileHandle(),
  )

  /**
   * ANARCI's borders for each reference part, by parent id (`<name>|VH`), from prerun:
   * `{ regions, error? }`. What the region tables start from when auto-detection is
   * switched off; `error` is why auto-detection would stop the run.
   */
  .output("referenceRegions", (ctx) =>
    ctx.prerun
      ?.resolve({ field: "referenceRegions", allowPermanentAbsence: true })
      ?.getDataAsJsonOrUndefined<Record<string, { regions?: RegionRow[]; error?: string }>>(),
  )

  .output("isRunning", (ctx) => ctx.outputs?.getIsReadyOrError() === false)

  /** One row per clone, produced by the run. Undefined until the block has run. */
  .output("clones", (ctx) => ctx.outputs?.resolve("clones")?.getDataAsJson<Clone[]>())

  /** Paths the pattern did not place. A file nobody can place is a result, not an absence. */
  .output("unmatched", (ctx) => ctx.outputs?.resolve("unmatched")?.getDataAsJson<string[]>())

  /** Clones no property reached. An absent reading and a poor one are different results. */
  .output("wellsWithoutProperties", (ctx) =>
    ctx.outputs?.resolve("wellsWithoutProperties")?.getDataAsJsonOrUndefined<string[]>(),
  )

  /** Sheet rows that landed on no trace. */
  .output("valuesWithoutWell", (ctx) =>
    ctx.outputs?.resolve("valuesWithoutWell")?.getDataAsJsonOrUndefined<string[]>(),
  )

  /**
   * What Tracy read, per file. The field exists only once the block has run on a
   * set that holds files, so its absence is normal rather than an error.
   */
  .output("traceReport", (ctx) =>
    ctx.outputs?.resolve(TRACE_REPORT)?.getDataAsJsonOrUndefined<TraceReport>(),
  )

  /**
   * The sequence table as p-columns. The page renders it with the platform's own
   * table, which brings filtering, sorting and the column chooser with it.
   */
  .outputWithStatus("sequencesTable", (ctx): PlDataTableModel | undefined => {
    const acc = ctx.outputs?.resolve({ field: "sequencesTable", allowPermanentAbsence: true });
    if (acc === undefined) return undefined;
    const provider = AccessorColumnsProvider(acc);
    // Every column we emit is keyed on the sequence axis, so any of them anchors
    // the table. `well` is the one that is never empty.
    const anchor = provider
      .getColumns()
      .find((c) => c.getSpec().name === "pl7.app/vdj/sequence/well")
      ?.getSpec();
    if (anchor === undefined) return undefined;
    return createPlDataTableV3(ctx, {
      // maxHops 0: the frame is self-contained, so no linker chains to follow.
      columns: { sources: [provider], anchors: { main: anchor }, selector: { maxHops: 0 } },
      tableState: ctx.data.sequenceTableState,
    });
  })

  /** One row per pair: its two chains side by side. */
  .outputWithStatus("pairsTable", (ctx): PlDataTableModel | undefined => {
    const acc = ctx.outputs?.resolve({ field: "pairsTable", allowPermanentAbsence: true });
    if (acc === undefined) return undefined;
    const provider = AccessorColumnsProvider(acc);
    const anchor = provider
      .getColumns()
      .find((c) => c.getSpec().name === "pl7.app/vdj/pair/well")
      ?.getSpec();
    if (anchor === undefined) return undefined;
    return createPlDataTableV3(ctx, {
      columns: { sources: [provider], anchors: { main: anchor }, selector: { maxHops: 0 } },
      tableState: ctx.data.pairTableState,
    });
  })

  /** One row per distinct clone, with every well it was seen in. */
  .outputWithStatus("clonesTable", (ctx): PlDataTableModel | undefined => {
    const acc = ctx.outputs?.resolve({ field: "clonesTable", allowPermanentAbsence: true });
    if (acc === undefined) return undefined;
    const provider = AccessorColumnsProvider(acc);
    const anchor = provider
      .getColumns()
      .find((c) => c.getSpec().name === "pl7.app/vdj/clone/wellCount")
      ?.getSpec();
    if (anchor === undefined) return undefined;
    return createPlDataTableV3(ctx, {
      columns: { sources: [provider], anchors: { main: anchor }, selector: { maxHops: 0 } },
      tableState: ctx.data.cloneTableState,
    });
  })

  /** One row per plate: how its wells came out. */
  .outputWithStatus("plateSummaryTable", (ctx): PlDataTableModel | undefined => {
    const acc = ctx.outputs?.resolve({ field: "plateSummaryTable", allowPermanentAbsence: true });
    if (acc === undefined) return undefined;
    const provider = AccessorColumnsProvider(acc);
    const anchor = provider
      .getColumns()
      .find((c) => c.getSpec().name === "pl7.app/vdj/qc/wells")
      ?.getSpec();
    if (anchor === undefined) return undefined;
    return createPlDataTableV3(ctx, {
      columns: { sources: [provider], anchors: { main: anchor }, selector: { maxHops: 0 } },
      tableState: ctx.data.plateTableState,
    });
  })

  // Each chart's frame holds its value and the plate, and nothing else. GraphMaker
  // binds any further sibling to a colour or facet slot of its own accord, which
  // overlays or empties the plot; the UI binds both columns it is given.
  .outputWithStatus("readQualityPf", (ctx): PFrameHandle | undefined => {
    const acc = ctx.outputs?.resolve({ field: "readsTable", allowPermanentAbsence: true });
    const col = readColumn(acc, READ_QUALITY);
    const plate = readColumn(acc, READ_PLATE);
    const well = readColumn(acc, READ_WELL);
    return col && plate ? ctx.createPFrame(well ? [col, plate, well] : [col, plate]) : undefined;
  })

  .output("readQualitySpec", (ctx): PColumnIdAndSpec | undefined => {
    const acc = ctx.outputs?.resolve({ field: "readsTable", allowPermanentAbsence: true });
    const col = readColumn(acc, READ_QUALITY);
    return col ? { columnId: col.id, spec: col.spec } : undefined;
  })

  .outputWithStatus("readLengthPf", (ctx): PFrameHandle | undefined => {
    const acc = ctx.outputs?.resolve({ field: "readsTable", allowPermanentAbsence: true });
    const col = readColumn(acc, READ_LENGTH);
    const plate = readColumn(acc, READ_PLATE);
    const well = readColumn(acc, READ_WELL);
    return col && plate ? ctx.createPFrame(well ? [col, plate, well] : [col, plate]) : undefined;
  })

  .output("readLengthSpec", (ctx): PColumnIdAndSpec | undefined => {
    const acc = ctx.outputs?.resolve({ field: "readsTable", allowPermanentAbsence: true });
    const col = readColumn(acc, READ_LENGTH);
    return col ? { columnId: col.id, spec: col.spec } : undefined;
  })

  .output("readPlateSpec", (ctx): PColumnIdAndSpec | undefined => {
    const acc = ctx.outputs?.resolve({ field: "readsTable", allowPermanentAbsence: true });
    const col = readColumn(acc, READ_PLATE);
    return col ? { columnId: col.id, spec: col.spec } : undefined;
  })

  // Every well-level column, so the scientist can colour the plate by any of them.
  .outputWithStatus("plateMapPf", (ctx): PFrameHandle | undefined => {
    const columns = ctx.outputs
      ?.resolve({ field: "plateMap", allowPermanentAbsence: true })
      ?.getPColumns();
    return columns && columns.length > 0 ? ctx.createPFrame(columns) : undefined;
  })

  /** The verdict column, which the plate map shows first. Its axes are plate, row and column. */
  .output("plateMapVerdictSpec", (ctx): PColumnIdAndSpec | undefined => {
    const acc = ctx.outputs?.resolve({ field: "plateMap", allowPermanentAbsence: true });
    const col = readColumn(acc, PLATE_MAP_VERDICT);
    return col ? { columnId: col.id, spec: col.spec } : undefined;
  })

  /**
   * The axis the viewer's rows are keyed on. The clones table carries the same keys
   * under its own axis, so its selection is re-keyed onto this one to open the viewer.
   */
  .output(
    "variantAxisSpec",
    (ctx) =>
      ctx.outputs
        ?.resolve({ field: "variants", allowPermanentAbsence: true })
        ?.getPColumns()
        ?.find((c) => c.spec.axesSpec.length === 1)?.spec.axesSpec[0],
  )

  /** The run's QC summary. The per-sequence rows are in `sequencesTable`. */
  .output("annotation", (ctx) =>
    ctx.outputs?.resolve(ANNOTATION)?.getDataAsJsonOrUndefined<AnnotationReport>(),
  )

  // The AIRR Rearrangement file of the exported clones, for the download button. A
  // project last run before the export existed has no `airr`, so its absence is normal.
  .output("airrFile", (ctx) =>
    ctx.outputs
      ?.resolve({ field: "airr", assertFieldType: "Input", allowPermanentAbsence: true })
      ?.getRemoteFileHandle(),
  )

  // A many-reads set's consensuses per sequence (`SequenceConsensuses[]`, JSON), for the
  // side panel. Other sets have none, so its absence is normal.
  .output("consensusesFile", (ctx) =>
    ctx.outputs
      ?.resolve({ field: "consensuses", assertFieldType: "Input", allowPermanentAbsence: true })
      ?.getFileHandle(),
  )

  // A project exported as a template and re-applied comes back with the settings
  // it went out with. Deliberately without `traceFiles`: handles belong to the
  // machine that uploaded them.
  .templateParams((data) => ({
    form: data.form,
    // Combined or per-file: without it a combined set returns as per-file, matching
    // the header pattern against file paths.
    fileShape: data.fileShape,
    namePattern: data.namePattern,
    tableMapping: data.tableMapping,
    qualityThreshold: data.qualityThreshold,
    numberingScheme: data.numberingScheme,
    species: data.species,
    exportWells: data.exportWells,
  }))

  .title(() => "Clone Annotation")

  .subtitle((ctx) => ctx.data.name.trim() || DEFAULT_NAME)

  // Always offered, so a block that has not run yet shows where the results
  // will appear rather than hiding it. Read Quality charts Phred per read, so it
  // is dropped for a form that carries no quality.
  .sections((ctx) => {
    const nameId = identityInfo(ctx.data).isName;
    const sections: Array<{ type: "link"; href: `/${string}`; label: string }> = [
      { type: "link", href: "/", label: isTableForm(ctx.data.form) ? "Table" : "Files" },
      { type: "link", href: "/qc", label: nameId ? "Sequence QC" : "Plate View" },
    ];
    // Read Quality charts Phred per read. A trace and a FASTQ carry it; both FASTA
    // forms are letters only. An absent form reads as trace, the same fallback the
    // workflow uses, so the page does not vanish while the block runs as a trace set.
    const form = ctx.data.form ?? "trace";
    if (form === "trace" || form === "fastqNt" || form === "fastqOnt") {
      sections.push({ type: "link", href: "/read-quality", label: "Read Quality" });
    }
    sections.push({ type: "link", href: "/results", label: "Results" });
    return sections;
  })
  .done();

export type BlockOutputs = InferOutputsType<typeof platforma>;
