import { describe, expect, test } from "vitest";
import type { Receptor } from "@platforma-open/milaboratories.clone-annotation.kind";
import { fieldAccepts, PathPattern } from "../path_pattern";
import { runNumberingScheme, speciesIssue, speciesOptionsFor } from "../receptors";

describe("receptor settings", () => {
  test("a T-cell receptor set is numbered by IMGT, whatever scheme was picked", () => {
    expect(runNumberingScheme({ receptor: "TCRAB", numberingScheme: "kabat" })).toBe("imgt");
    expect(runNumberingScheme({ receptor: "TCRGD" })).toBe("imgt");
    expect(runNumberingScheme({ receptor: "IG", numberingScheme: "kabat" })).toBe("kabat");
    expect(runNumberingScheme({ numberingScheme: "chothia" })).toBe("chothia");
  });

  test("the species offered are those with the receptor's genes", () => {
    const values = (r: Parameters<typeof speciesOptionsFor>[0]) =>
      speciesOptionsFor(r)
        .map((o) => o.value)
        .sort();
    expect(values("TCRGD")).toEqual(["hsa", "mmu"]);
    expect(values("TCRAB")).toEqual(["hsa", "mfas", "mmu", "mmul", "rat", "spalax"]);
    expect(values("IG")).toHaveLength(14);
    expect(values(undefined)).toEqual(values("IG"));
  });

  test("the heavy-chain note is about antibodies only", () => {
    const label = (r: "IG" | "TCRAB") =>
      speciesOptionsFor(r).find((o) => o.value === "spalax")?.label;
    expect(label("IG")).toBe("Blind mole rat (Spalax galili), heavy-chain genes only");
    expect(label("TCRAB")).toBe("Blind mole rat (Spalax galili)");
  });

  test("a species without the receptor's genes can't run", () => {
    expect(speciesIssue("TCRAB", "rabbit")).toMatch(/No T-cell receptor genes/);
    expect(speciesIssue("TCRGD", "rat")).toMatch(/No T-cell receptor genes/);
    expect(speciesIssue("TCRAB", "rat")).toBeUndefined();
    expect(speciesIssue("IG", "rabbit")).toBeUndefined();
    expect(speciesIssue(undefined, "rabbit")).toBeUndefined();
    expect(speciesIssue("TCRAB", undefined)).toBeUndefined();
  });
});

describe("T-cell chain names in a file name", () => {
  const chainOf = (path: string, receptor: Receptor | undefined = "TCRAB") =>
    PathPattern.parse("{{Plate}}_{{Well}}_{{Chain}}.fasta", receptor).match(path)?.chain?.value;

  test.each(["TRA", "TRB", "TRG", "TRD", "TCRA", "TCRB", "alpha", "Beta", "gamma", "delta"])(
    "%s is a chain",
    (chain) => expect(chainOf(`P1_A01_${chain}.fasta`)).toBe(chain),
  );

  test("in an antibody set they are no chain words", () => {
    for (const receptor of ["IG", undefined] as const) {
      const p = PathPattern.parse("{{Plate}}_{{Well}}_{{Chain}}.fasta", receptor);
      expect(p.match("P1_A01_gamma.fasta")).toBeUndefined();
      expect(p.match("P1_A01_kappa.fasta")?.chain?.value).toBe("kappa");
      expect(fieldAccepts("chain", "gamma", receptor)).toBe(false);
    }
    expect(fieldAccepts("chain", "gamma", "TCRGD")).toBe(true);
  });

  test("a single letter is not, unless the pattern lists it", () => {
    expect(chainOf("P1_A01_B.fasta")).toBeUndefined();
    const listed = PathPattern.parse("{{Plate}}_{{Well}}_{{Chain:A|B}}.fasta");
    expect(listed.match("P1_A01_B.fasta")?.chain?.value).toBe("B");
  });
});
