import { describe, expect, test } from "vitest";
import {
  cleanLeadSequence,
  leadIssue,
  leadParts,
  numberableLeads,
  regionRowNames,
  scfvHeavyFirst,
  regionsIssue,
  runLeads,
  subRegionsOf,
} from "../leads";

describe("leads", () => {
  test("a pasted sequence loses whitespace and numbering", () => {
    expect(cleanLeadSequence(" 1 gagg tg\n61 cagc ")).toBe("GAGGTGCAGC");
  });

  test("an empty row is ignored, not an error", () => {
    expect(leadIssue({ name: "", vh: "" })).toBeUndefined();
    expect(runLeads([{ name: " ", vh: "" }])).toEqual([]);
  });

  test("a lead with no form is a VH and VL lead", () => {
    expect(leadParts({ name: "L1" }).map((p) => p.label)).toEqual(["VH", "VL"]);
    expect(leadParts({ name: "L1", form: "scfv" }).map((p) => p.label)).toEqual(["scFv"]);
  });

  test("a lead needs a name and the sequence its form requires", () => {
    expect(leadIssue({ name: "", vh: "ACGT" })).toBe("The reference needs a name");
    expect(leadIssue({ name: "L1" })).toBe("Give the reference its VH sequence");
    expect(leadIssue({ name: "L1", vl: "ACGT" })).toBe("Give the reference its VH sequence");
    expect(leadIssue({ name: "L1", vh: "ACGT" })).toBeUndefined();
    expect(leadIssue({ name: "L1", form: "scfv", vh: "ACGT" })).toBe(
      "Give the reference its scFv sequence",
    );
    expect(leadIssue({ name: "L1", vh: "ACGT", vl: "EVQLVESGG" })).toBe(
      "VL is not a nucleotide sequence",
    );
    expect(leadIssue({ name: "A|B", vh: "ACGT" })).toBe("A reference name cannot contain |");
  });

  test("a sequence of the form not chosen is kept but not checked", () => {
    expect(leadIssue({ name: "L1", form: "scfv", scfv: "ACGT", vh: "not dna" })).toBeUndefined();
  });

  test("the run gets only the chosen form's sequences, cleaned", () => {
    expect(runLeads([{ name: " L1 ", vh: "acg t", scfv: "GGGG" }])).toEqual([
      { name: "L1", vh: "ACGT", vl: "", scfv: "" },
    ]);
    expect(runLeads([{ name: "L2", form: "scfv", vh: "ACGT", scfv: "gg cc" }])).toEqual([
      { name: "L2", vh: "", vl: "", scfv: "GGCC" },
    ]);
  });

  test("the run refuses a bad or repeated lead", () => {
    expect(() => runLeads([{ name: "L1", vh: "XYZ" }])).toThrow(/L1/);
    expect(() =>
      runLeads([
        { name: "L1", vh: "ACGT" },
        { name: "L1", vh: "ACGT" },
      ]),
    ).toThrow(/Two references/);
  });
});

describe("reference regions", () => {
  const vh = "A".repeat(30);
  const rows = (cdr3: number, children?: { name: string; length: number }[]) => [
    { name: "Upstream", length: 0 },
    { name: "FR1", length: 3 },
    { name: "CDR1", length: 3 },
    { name: "FR2", length: 3 },
    { name: "CDR2", length: 3 },
    { name: "FR3", length: 3 },
    { name: "CDR3", length: cdr3, children },
    { name: "FR4", length: 3 },
    { name: "Downstream", length: 12 - cdr3 },
  ];

  test("a table that adds up to the sequence passes", () => {
    expect(regionsIssue("VH", "vh", rows(6), 30)).toBeUndefined();
  });

  test("a table that does not add up says by how much", () => {
    expect(regionsIssue("VH", "vh", rows(6), 33)).toBe(
      "VH regions add up to 30 nt, but the sequence is 33 nt",
    );
  });

  test("an empty region, a missing one or an unknown one is refused", () => {
    expect(regionsIssue("VH", "vh", rows(0), 30)).toBe("VH CDR3 is empty");
    expect(
      regionsIssue(
        "VH",
        "vh",
        rows(6).filter((r) => r.name !== "CDR2"),
        27,
      ),
    ).toBe("VH is missing a region");
    expect(regionsIssue("VH", "vh", [...rows(6), { name: "Hinge", length: 0 }], 30)).toBe(
      "VH has an unknown region Hinge",
    );
  });

  test("sub-regions must tile their row and have usable names", () => {
    const graft = [
      { name: "Graft", length: 4 },
      { name: "Rest", length: 2 },
    ];
    expect(regionsIssue("VH", "vh", rows(6, graft), 30)).toBeUndefined();
    expect(regionsIssue("VH", "vh", rows(6, [{ name: "Graft", length: 4 }]), 30)).toBe(
      "VH CDR3: sub-regions add up to 4 nt, the region is 6 nt",
    );
    expect(regionsIssue("VH", "vh", rows(6, [{ name: "my graft", length: 6 }]), 30)).toBe(
      'VH sub-region "my graft": use letters, digits and _ only',
    );
    expect(regionsIssue("VH", "vh", rows(6, [{ name: "FR1", length: 6 }]), 30)).toBe(
      "VH sub-region FR1: the name is already used",
    );
  });

  test("an scFv table holds both domains and the linker", () => {
    const names = regionRowNames("scfv", false);
    expect(names[1]).toBe("L_FR1");
    expect(names).toContain("Linker");
    expect(names).toHaveLength(17);
  });

  test("with manual regions the run carries the tables and their sub-regions", () => {
    const lead = { name: "G", vh, regions: { vh: rows(6, [{ name: "Graft", length: 6 }]) } };
    expect(leadIssue({ name: "G", vh }, true)).toBe("Set the regions of VH");
    const out = runLeads([lead], true);
    expect(out[0].regions?.vh).toHaveLength(9);
    expect(subRegionsOf(out)).toEqual([{ side: "heavy", name: "Graft" }]);
    expect(runLeads([lead])[0].regions).toBeUndefined();
  });

  test("prerun numbers only the usable references and never throws", () => {
    expect(
      numberableLeads([
        { name: "A", vh: "ACGT" },
        { name: "B", vh: "XYZ" },
      ]),
    ).toHaveLength(1);
    expect(
      numberableLeads([
        { name: "A", vh: "ACGT" },
        { name: "A", vh: "ACGT" },
      ]),
    ).toEqual([]);
  });
});

describe("scfvHeavyFirst", () => {
  const rows = (heavyFirst: boolean) =>
    regionRowNames("scfv", heavyFirst).map((name) => ({ name, length: 0 }));

  test("reads the order off the first domain row", () => {
    expect(scfvHeavyFirst(rows(true))).toBe(true);
    expect(scfvHeavyFirst(rows(false))).toBe(false);
  });

  test("is not fooled by a name both orders carry", () => {
    // Both tables hold L_FR1 and H_FR1; only their positions differ.
    for (const heavyFirst of [true, false]) {
      const names = rows(heavyFirst).map((r) => r.name);
      expect(names).toContain("L_FR1");
      expect(names).toContain("H_FR1");
    }
  });

  test("says nothing about a table with no domain rows", () => {
    expect(scfvHeavyFirst(undefined)).toBeUndefined();
    expect(scfvHeavyFirst([])).toBeUndefined();
    expect(scfvHeavyFirst([{ name: "Upstream", length: 3 }])).toBeUndefined();
  });
});
