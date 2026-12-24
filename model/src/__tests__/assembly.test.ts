import { describe, expect, test } from "vitest";
import {
  ASSEMBLE_CLONES_BY_OPTIONS,
  DEFAULT_ASSEMBLE_CLONES_BY,
  imputationApplies,
} from "../index";
import { ASSEMBLE_CLONES_BY } from "@platforma-open/milaboratories.clone-annotation.kind";

describe("the assembling feature", () => {
  test("the whole domain is the default", () => {
    expect(DEFAULT_ASSEMBLE_CLONES_BY).toBe("VDJRegion");
  });

  test("every offered value is one the kind accepts", () => {
    const accepted = new Set<string>(ASSEMBLE_CLONES_BY);
    for (const option of ASSEMBLE_CLONES_BY_OPTIONS) {
      expect(accepted.has(option.value)).toBe(true);
    }
    expect(ASSEMBLE_CLONES_BY_OPTIONS.length).toBe(ASSEMBLE_CLONES_BY.length);
  });
});

describe("whether imputation has anything to fill", () => {
  test("the whole domain and CDR3 leave nothing outside", () => {
    expect(imputationApplies("trace", "VDJRegion")).toBe(false);
    expect(imputationApplies("trace", "CDR3")).toBe(false);
  });

  test("a span leaves the regions on either side", () => {
    expect(imputationApplies("trace", "FR2_TO_FR4")).toBe(true);
    expect(imputationApplies("trace", "{FR2Begin:CDR3End}")).toBe(true);
  });

  test("an amino-acid set has no germline to fill from", () => {
    expect(imputationApplies("fastaAa", "FR2_TO_FR4")).toBe(false);
  });

  test("an unset feature reads as the default", () => {
    expect(imputationApplies(undefined, undefined)).toBe(false);
  });
});
