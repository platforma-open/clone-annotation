import type {
  PathPattern,
  PathPatternMatch,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { normalizeWell, readEnd } from "@platforma-open/milaboratories.clone-annotation.model";
import type { SelectedFile } from "./trace_set";

export type ValueCount = { value: string; count: number };

export type FieldSummary = {
  /** What the scientist sees: Name, Plate, Well, Chain, Direction, or a tag's own name. */
  label: string;
  kind: "name" | "plate" | "well" | "chain" | "direction" | "tag";
  /** Most common first, so a field that captured junk shows its junk at the front. */
  values: ValueCount[];
};

const collator = new Intl.Collator(undefined, { numeric: true });

function countValues(values: string[]): ValueCount[] {
  const counts = new Map<string, number>();
  for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1);
  return [...counts]
    .map(([value, count]) => ({ value, count }))
    .sort((a, b) => b.count - a.count || collator.compare(a.value, b.value));
}

/** The distinct values each field of the pattern took over the matched files. */
export function summarizeFields(files: SelectedFile[], pattern: PathPattern): FieldSummary[] {
  const matches = files.flatMap((f) => (f.match ? [f.match] : []));
  const field = (
    label: string,
    kind: FieldSummary["kind"],
    pick: (m: PathPatternMatch) => string | undefined,
  ): FieldSummary => ({
    label,
    kind,
    values: countValues(matches.map(pick).map((v) => v ?? "")),
  });

  const out: FieldSummary[] = [];
  if (pattern.hasName) out.push(field("Name", "name", (m) => m.name?.value));
  if (pattern.hasPlate) out.push(field("Plate", "plate", (m) => m.plate?.value));
  if (pattern.hasWell) out.push(field("Well", "well", (m) => m.well?.value));
  if (pattern.hasChain) out.push(field("Chain", "chain", (m) => m.chain?.value));
  if (pattern.hasDirection) out.push(field("Direction", "direction", (m) => m.direction?.value));
  for (const tag of pattern.tags) out.push(field(tag, "tag", (m) => m.tags?.[tag]?.value));
  return out;
}

export type SelectionGroups = {
  /** Each entry is two or more files that claim the same plate, well, chain and direction. */
  collisions: SelectedFile[][];
  /** Unmatched files, one entry per reason, the largest first. No reason means no pattern yet. */
  unmatched: { reason?: string; files: SelectedFile[] }[];
  /** Matched files that collide with nothing. */
  matched: SelectedFile[];
};

// The same well and direction rules the workflow gets, so A1 + F and A01 + fwd
// show as the one read they become.
/** The pool a many-reads set (nanopore) reads a file into, keyed as the workflow
 * pools it: plate, name, the well normalised as the model passes it, and chain. */
export function poolKey(m: PathPatternMatch): string {
  return [
    m.plate?.value ?? "",
    m.name?.value ?? "",
    m.well ? normalizeWell(m.well.value) : "",
    m.chain?.value ?? "",
  ].join("\u0000");
}

function identity(m: PathPatternMatch): string {
  const direction = m.direction ? (readEnd(m.direction.value) ?? m.direction.value) : "";
  return [poolKey(m), direction].join("\u0000");
}

// `pooled`: a many-reads set (nanopore) pools every file of a well and chain, so
// files sharing an identity are not a clash; the pattern checks name those wells.
export function groupSelection(files: SelectedFile[], pooled = false): SelectionGroups {
  const byIdentity = new Map<string, SelectedFile[]>();
  const byReason = new Map<string | undefined, SelectedFile[]>();
  const add = <K>(map: Map<K, SelectedFile[]>, key: K, f: SelectedFile) => {
    const list = map.get(key);
    if (list) list.push(f);
    else map.set(key, [f]);
  };
  for (const f of files) {
    if (f.match) add(byIdentity, identity(f.match), f);
    else add(byReason, f.reason, f);
  }
  const groups = [...byIdentity.values()];
  if (pooled) {
    return {
      collisions: [],
      unmatched: [...byReason]
        .map(([reason, files]) => ({ reason, files }))
        .sort((a, b) => b.files.length - a.files.length),
      matched: groups.flat(),
    };
  }
  return {
    collisions: groups.filter((g) => g.length > 1),
    unmatched: [...byReason]
      .map(([reason, files]) => ({ reason, files }))
      .sort((a, b) => b.files.length - a.files.length),
    matched: groups.filter((g) => g.length === 1).flat(),
  };
}

function examples(values: string[], n = 3): string {
  return values.slice(0, n).join(", ");
}

function wellName(m: PathPatternMatch): string {
  const well = m.well?.value ?? m.name?.value ?? "";
  return m.plate ? `${m.plate.value} ${well}` : well;
}

/**
 * For a many-reads set (nanopore): the wells, per declared chain, that the pattern
 * gives more than one file. Every file of a well (and chain) is pooled into one set
 * of consensus sequences. Shown with the pattern checks: pooling is usually
 * intended, but it is also what a pattern that misses the part telling two wells
 * apart looks like.
 */
export function pooledFiles(files: SelectedFile[]): string | undefined {
  const counts = new Map<string, number>();
  const labels = new Map<string, string>();
  for (const f of files) {
    if (!f.match) continue;
    const key = poolKey(f.match);
    if (!labels.has(key)) {
      labels.set(key, [wellName(f.match), f.match.chain?.value].filter(Boolean).join(" "));
    }
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  // Compared by code unit, so the examples come out in the same order everywhere.
  const pooled = [...counts]
    .filter(([, n]) => n > 1)
    .map(([key, n]) => [labels.get(key) ?? "", n] as const)
    .sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  if (pooled.length === 0) return undefined;
  return `${pooled.length} ${pooled.length === 1 ? "well has" : "wells have"} more than one file. Their reads are pooled into one set of consensus sequences per well, for example ${examples(
    pooled.map(([label, n]) => `${label} (${n} files)`),
  )}.`;
}

/**
 * Signs that the pattern reads the wrong part of the name. A file can fit the
 * pattern and still give values that make no sense together, and only the whole
 * selection shows it.
 */
export function checkSelection(files: SelectedFile[], pattern: PathPattern): string[] {
  const matches = files.flatMap((f) => (f.match ? [f.match] : []));
  if (matches.length < 2) return [];
  const out: string[] = [];
  const distinct = (pick: (m: PathPatternMatch) => string) => [...new Set(matches.map(pick))];

  // A clone's identity is plate and well, or the record name for a name-keyed set.
  // The name must be in the key, or every name set, whose well is empty, looks like
  // one clone to the checks below.
  const identityKey = (m: PathPatternMatch) =>
    `${m.plate?.value ?? ""}\u0000${m.well?.value ?? ""}\u0000${m.name?.value ?? ""}`;
  const unit = pattern.hasName ? "records" : "files";
  const clone = pattern.hasName ? "name" : "well";

  // All records sharing one identity means the pattern reads nothing that tells
  // them apart.
  if (distinct(identityKey).length === 1)
    out.push(`All ${matches.length} ${unit} read the same ${clone}, ${wellName(matches[0]!)}.`);

  if (pattern.hasPlate && distinct((m) => m.plate?.value ?? "").length === matches.length)
    out.push(
      "Every file has its own plate. The plate may be reading a part that changes per file.",
    );

  const partners = (
    groupBy: (m: PathPatternMatch) => string,
    partner: (m: PathPatternMatch) => string,
  ) => {
    const seen = new Map<string, { first: PathPatternMatch; values: Set<string> }>();
    for (const m of matches) {
      const key = groupBy(m);
      const entry = seen.get(key) ?? { first: m, values: new Set<string>() };
      entry.values.add(partner(m));
      seen.set(key, entry);
    }
    const all = [...seen.values()];
    return { total: all.length, lone: all.filter((e) => e.values.size === 1) };
  };

  if (pattern.hasChain && distinct((m) => m.chain?.value ?? "").length > 1) {
    const { total, lone } = partners(identityKey, (m) => m.chain?.value ?? "");
    if (lone.length > 0)
      out.push(
        `${lone.length} of ${total} ${unit === "records" ? "names" : "wells"} have only one chain, for example ${examples(
          lone.map((e) => `${wellName(e.first)} (${e.first.chain?.value ?? ""})`),
        )}.`,
      );
  }

  if (pattern.hasDirection) {
    const directions = distinct((m) => m.direction?.value ?? "");
    if (directions.length > 2)
      out.push(
        `Direction has ${directions.length} values: ${examples(
          directions,
          5,
        )}. Check that each one means forward or reverse.`,
      );
    if (directions.length > 1) {
      const { total, lone } = partners(
        (m) => `${identityKey(m)}\u0000${m.chain?.value ?? ""}`,
        (m) => m.direction?.value ?? "",
      );
      if (lone.length > 0)
        out.push(
          `${lone.length} of ${total} reads have only one direction, for example ${examples(
            lone.map(
              (e) =>
                `${[wellName(e.first), e.first.chain?.value]
                  .filter(Boolean)
                  .join(" ")} (${e.first.direction?.value ?? ""})`,
            ),
          )}.`,
        );
    }
  }

  return out;
}
