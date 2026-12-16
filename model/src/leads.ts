/** How a lead is given: a VH and an optional VL, or the whole scFv construct. */
export type LeadForm = "chains" | "scfv";

/** A named stretch of a reference part, in nucleotides. */
export type RegionPiece = { name: string; length: number };

/** A row of a part's region table. `children` name a graft inside it and tile it exactly. */
export type RegionRow = RegionPiece & { children?: RegionPiece[] };

export type LeadField = "vh" | "vl" | "scfv";

/**
 * A lead antibody the clones are compared to. In the `chains` form it is a VH and
 * an optional VL, for sets read one chain per sequence; in the `scfv` form it is the
 * whole construct, for scFv reads. A read must cover its parent end to end to get a
 * call. Only the chosen form's sequences reach the run; the others are kept so that
 * switching back does not lose them.
 */
export type Lead = {
  name: string;
  /** Absent means `chains`. */
  form?: LeadForm;
  vh?: string;
  vl?: string;
  scfv?: string;
  /** Each part's region table, used when region auto-detection is off. */
  regions?: Partial<Record<LeadField, RegionRow[]>>;
};

/** Which domain an scFv reads first. ANARCI reports the real order; a table set by hand
 * has to be told, because both constructs are built and the lengths alone cannot say. */
export const SCFV_ORDER_OPTIONS = [
  { label: "Heavy first", value: true },
  { label: "Light first", value: false },
] as const;

export const LEAD_FORM_OPTIONS = [
  { label: "VH + VL", value: "chains" },
  { label: "scFv", value: "scfv" },
] as const;

const FORM_PARTS = {
  chains: [
    { field: "vh", label: "VH", required: true },
    { field: "vl", label: "VL", required: false },
  ],
  scfv: [{ field: "scfv", label: "scFv", required: true }],
} as const;

/** The sequence fields the lead's form uses, in order. */
export function leadParts(lead: Lead) {
  return FORM_PARTS[lead.form ?? "chains"];
}

/** A pasted sequence with whitespace and numbering removed, in upper case. */
export function cleanLeadSequence(seq: string | undefined): string {
  return (seq ?? "").replace(/[\s\d]/g, "").toUpperCase();
}

/** Bases outside the domain(s), at either end of a part. */
export const UPSTREAM = "Upstream";
export const DOWNSTREAM = "Downstream";
export const LINKER = "Linker";
export const DOMAIN_REGIONS = ["FR1", "CDR1", "FR2", "CDR2", "FR3", "CDR3", "FR4"] as const;

/** The rows a part's table holds, in order: one domain, or an scFv's two around the linker. */
export function regionRowNames(field: LeadField, heavyFirst = true): string[] {
  if (field !== "scfv") return [UPSTREAM, ...DOMAIN_REGIONS, DOWNSTREAM];
  const [first, second] = heavyFirst ? ["H_", "L_"] : ["L_", "H_"];
  return [
    UPSTREAM,
    ...DOMAIN_REGIONS.map((r) => first + r),
    LINKER,
    ...DOMAIN_REGIONS.map((r) => second + r),
    DOWNSTREAM,
  ];
}

/** Whether an scFv table reads the heavy domain first, from the rows it holds.
 *
 * Both orders hold every region of both domains, so the presence of a name says nothing.
 * What tells them apart is which domain the first region row belongs to. */
export function scfvHeavyFirst(rows: RegionRow[] | undefined): boolean | undefined {
  const first = rows?.find((r) => r.name === "H_FR1" || r.name === "L_FR1");
  return first === undefined ? undefined : first.name === "H_FR1";
}

const NAME_RE = /^[A-Za-z0-9_]+$/;

function isLength(v: number) {
  return Number.isInteger(v) && v >= 0;
}

/** What is wrong with a part's region table, or undefined. */
export function regionsIssue(
  label: string,
  field: LeadField,
  rows: RegionRow[] | undefined,
  length: number,
): string | undefined {
  if (!rows || rows.length === 0) return `Set the regions of ${label}`;
  const names = rows.map((r) => r.name);
  const allowed = new Set([...regionRowNames(field, true), ...regionRowNames(field, false)]);
  const odd = names.find((n) => !allowed.has(n));
  if (odd !== undefined) return `${label} has an unknown region ${odd}`;
  if (new Set(names).size !== names.length) return `${label} lists a region twice`;
  const domain = rows.filter(
    (r) => r.name !== UPSTREAM && r.name !== DOWNSTREAM && r.name !== LINKER,
  );
  if (domain.length !== (field === "scfv" ? 14 : 7)) return `${label} is missing a region`;
  const bad = rows.find((r) => !isLength(r.length));
  if (bad) return `${label} ${bad.name}: the length must be a whole number of nucleotides`;
  const empty = domain.find((r) => r.length === 0);
  if (empty) return `${label} ${empty.name} is empty`;
  const total = rows.reduce((s, r) => s + r.length, 0);
  if (total !== length)
    return `${label} regions add up to ${total} nt, but the sequence is ${length} nt`;

  const subNames = new Set<string>();
  for (const row of rows) {
    const children = row.children ?? [];
    if (children.length === 0) continue;
    for (const c of children) {
      if (!NAME_RE.test(c.name))
        return `${label} sub-region "${c.name}": use letters, digits and _ only`;
      if (allowed.has(c.name) || subNames.has(c.name))
        return `${label} sub-region ${c.name}: the name is already used`;
      if (!isLength(c.length) || c.length === 0)
        return `${label} sub-region ${c.name}: the length must be at least 1 nucleotide`;
      subNames.add(c.name);
    }
    const sum = children.reduce((s, c) => s + c.length, 0);
    if (sum !== row.length)
      return `${label} ${row.name}: sub-regions add up to ${sum} nt, the region is ${row.length} nt`;
  }
  return undefined;
}

/**
 * What is wrong with a lead, or undefined. A lead with no name and no sequence is
 * ignored. With `manualRegions`, each part's region table is checked too.
 */
export function leadIssue(lead: Lead, manualRegions = false): string | undefined {
  const parts = leadParts(lead).map((p) => ({ ...p, seq: cleanLeadSequence(lead[p.field]) }));
  const given = parts.filter((p) => p.seq !== "");
  if (lead.name.trim() === "") return given.length > 0 ? "The reference needs a name" : undefined;
  if (lead.name.includes("|")) return "A reference name cannot contain |";
  const missing = parts.find((p) => p.required && p.seq === "");
  if (missing) return `Give the reference its ${missing.label} sequence`;
  const bad = given.find((p) => /[^ACGTN]/.test(p.seq));
  if (bad) return `${bad.label} is not a nucleotide sequence`;
  if (!manualRegions) return undefined;
  for (const p of given) {
    const issue = regionsIssue(p.label, p.field, lead.regions?.[p.field], p.seq.length);
    if (issue) return issue;
  }
  return undefined;
}

/**
 * The leads the run compares to, cleaned. Throws on a lead that cannot be used.
 * With `manualRegions`, each used part carries its region table.
 */
export function runLeads(leads: Lead[] | undefined, manualRegions = false): Lead[] {
  const out: Lead[] = [];
  const names = new Set<string>();
  for (const lead of leads ?? []) {
    const issue = leadIssue(lead, manualRegions);
    if (issue !== undefined) throw new Error(`Reference "${lead.name.trim()}": ${issue}`);
    const name = lead.name.trim();
    if (name === "") continue;
    if (names.has(name)) throw new Error(`Two references are named "${name}"`);
    names.add(name);
    const scfv = (lead.form ?? "chains") === "scfv";
    const cleaned: Lead = {
      name,
      vh: scfv ? "" : cleanLeadSequence(lead.vh),
      vl: scfv ? "" : cleanLeadSequence(lead.vl),
      scfv: scfv ? cleanLeadSequence(lead.scfv) : "",
    };
    if (manualRegions) {
      const regions: Partial<Record<LeadField, RegionRow[]>> = {};
      for (const p of leadParts(lead)) {
        if (cleaned[p.field] && lead.regions?.[p.field]) regions[p.field] = lead.regions[p.field];
      }
      cleaned.regions = regions;
    }
    out.push(cleaned);
  }
  return out;
}

/** The leads prerun numbers, for the region tables: the usable ones, never throwing. */
export function numberableLeads(leads: Lead[] | undefined): Lead[] {
  const usable = (leads ?? []).filter((l) => l.name.trim() !== "" && leadIssue(l) === undefined);
  try {
    return runLeads(usable);
  } catch {
    return [];
  }
}

export type SubRegion = { side: "heavy" | "light"; name: string };

/** The named sub-regions the run's tables carry, as the workflow's column list. */
export function subRegionsOf(leads: Lead[]): SubRegion[] {
  const out: SubRegion[] = [];
  const seen = new Set<string>();
  for (const lead of leads) {
    for (const [field, rows] of Object.entries(lead.regions ?? {}) as [LeadField, RegionRow[]][]) {
      for (const row of rows ?? []) {
        let side: SubRegion["side"] | undefined =
          field === "vh" ? "heavy" : field === "vl" ? "light" : undefined;
        if (field === "scfv")
          side = row.name.startsWith("H_")
            ? "heavy"
            : row.name.startsWith("L_")
              ? "light"
              : undefined;
        for (const c of row.children ?? []) {
          const key = `${side}\u0000${c.name}`;
          if (side && !seen.has(key)) {
            seen.add(key);
            out.push({ side, name: c.name });
          }
        }
      }
    }
  }
  return out;
}
