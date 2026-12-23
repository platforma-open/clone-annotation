<script setup lang="ts">
// The consensuses of one many-reads well, per side, after the merge: the entry the
// sequence row shows (Main) and every other one, from the calling stage.
import type {
  ConsensusEntry,
  SequenceConsensuses,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { RECEPTOR_WORDS } from "@platforma-open/milaboratories.clone-annotation.model";
import { AgGridTheme, PlSlideModal } from "@platforma-sdk/ui-vue";
import type { ColDef } from "ag-grid-enterprise";
import { AgGridVue } from "ag-grid-vue3";
import { computed } from "vue";
import { useApp } from "./app";

const open = defineModel<boolean>({ required: true });
const props = defineProps<{ title: string; entries: SequenceConsensuses[] }>();

type Row = Omit<ConsensusEntry, "alsoCalledIn" | "alsoPresentIn"> & {
  flags: string;
  alsoCalledIn: string;
  alsoPresentIn: string;
};

const app = useApp();
const receptor = computed(() => app.model.outputs.annotation?.receptor ?? "IG");
const words = computed(() => RECEPTOR_WORDS[receptor.value]);

const SIDES = ["heavy", "light"] as const;

// Listed entries grouped by side. A side's own call is Main; an entry of the other chain
// (a stray chain in the files) is Other. The side the file name gives says so.
function sidesOf(entries: SequenceConsensuses[]) {
  const named = new Set(entries.map((e) => e.namedSide).filter(Boolean));
  return SIDES.map((side) => {
    const name = words.value[side];
    const label = named.has(side) ? `${name} (named)` : name;
    const rows: Row[] = [];
    const reasons: string[] = [];
    for (const entry of entries) {
      for (const row of entry.consensusList ?? []) {
        if (row.side !== side) continue;
        rows.push({
          ...row,
          flags: [
            row.regionStatus === "Truncated" ? "Truncated" : "",
            row.otherChain ? "Other chain" : "",
            row.partnerChain ? "Partner chain" : "",
          ]
            .filter(Boolean)
            .join(", "),
          alsoCalledIn: row.alsoCalledIn.join(", "),
          alsoPresentIn: row.alsoPresentIn.join(", "),
        });
        if (row.type === "Main") reasons.push(...(entry.callReasons ?? []));
      }
    }
    rows.sort((a, b) => (a.type === b.type ? b.reads - a.reads : a.type === "Main" ? -1 : 1));
    return { side, label, rows, reasons: [...new Set(reasons)] };
  }).filter((s) => s.rows.length > 0);
}

// With a chain in the file names, each file (well and named chain) is called on its own:
// its heavy and light consensuses show together, each share out of that file's reads of
// the side, so a stray chain in the file is visible. Without one, a well's files are
// pooled and the well shows each side once.
const sections = computed(() => {
  const named = props.entries.some((e) => e.declaredChain);
  const groups = named
    ? props.entries.map((e) => ({
        key: e.id,
        title: `Files named ${e.declaredChain}`,
        entries: [e],
      }))
    : [{ key: "well", title: "", entries: props.entries }];
  const shown = groups
    .map((g) => ({ ...g, sides: sidesOf(g.entries) }))
    .filter((g) => g.sides.length > 0);
  // One file: the panel title already names it.
  return shown.length > 1 ? shown : shown.map((g) => ({ ...g, title: "" }));
});

// Every column flexes from its minimum, so the table fits the panel; headers wrap rather
// than cut.
const columnDefs = computed((): ColDef<Row>[] => [
  { headerName: "Consensus Type", field: "type", flex: 1, minWidth: 100 },
  { headerName: "Chain", field: "chain", flex: 1, minWidth: 70 },
  { headerName: "V Gene", field: "vGene", flex: 1.5, minWidth: 105 },
  { headerName: "J Gene", field: "jGene", flex: 1, minWidth: 80 },
  { headerName: "CDR3 aa", field: "cdr3Aa", flex: 2, minWidth: 120 },
  {
    headerName: "Reads",
    field: "reads",
    flex: 1,
    minWidth: 75,
    type: "numericColumn",
    headerTooltip: "Reads behind the entry; consensuses with the same V, J and CDR3 count as one",
  },
  {
    headerName: "Share",
    field: "share",
    flex: 1,
    minWidth: 75,
    type: "numericColumn",
    headerTooltip:
      `The entry's reads out of the counted reads of its ${words.value.heavy.toLowerCase()} or ${words.value.light.toLowerCase()} chain` +
      (receptor.value === "IG" ? " (kappa and lambda together)" : ""),
    valueFormatter: (p) =>
      p.value === null || p.value === undefined ? "" : `${Math.round(p.value * 100)}%`,
  },
  { headerName: "Productive", field: "productive", flex: 1, minWidth: 90 },
  { headerName: "Frameshift", field: "frameshift", flex: 1, minWidth: 90 },
  {
    headerName: "Flags",
    field: "flags",
    flex: 1,
    minWidth: 90,
    headerTooltip:
      "Truncated: the domain is cut short. Other chain: a consensus of the other chain in a file named for one chain, possibly contamination. Partner chain: the main consensus of the well's other file, leaking into this one",
  },
  {
    headerName: "Also Called In",
    field: "alsoCalledIn",
    flex: 1.5,
    minWidth: 100,
    headerTooltip: "Other wells whose call is the same clone",
  },
  {
    headerName: "Also Present In",
    field: "alsoPresentIn",
    flex: 1.5,
    minWidth: 100,
    headerTooltip: "Other wells that list the same clone without calling it",
  },
]);
</script>

<template>
  <PlSlideModal v-model="open" width="90%" close-on-outside-click shadow>
    <template #title>{{ title }}</template>
    <template v-for="sec in sections" :key="sec.key">
      <h3 v-if="sec.title" :class="$style.file">{{ sec.title }}</h3>
      <template v-for="s in sec.sides" :key="s.side">
        <h4 :class="$style.side">{{ s.label }}</h4>
        <p v-if="s.reasons.length > 0" :class="$style.reason">
          No call: {{ s.reasons.join(", ") }}
        </p>
        <AgGridVue
          :theme="AgGridTheme"
          :class="$style.grid"
          :rowData="s.rows"
          :columnDefs="columnDefs"
          :defaultColDef="{
            suppressHeaderMenuButton: true,
            wrapHeaderText: true,
            autoHeaderHeight: true,
          }"
          dom-layout="autoHeight"
        />
      </template>
    </template>
    <p v-if="sections.length === 0">No consensus in this well.</p>
  </PlSlideModal>
</template>

<style module>
.file {
  margin: 24px 0 0;
}

.side {
  margin: 16px 0 8px;
}

/* A side without a call is a failure, in the error colour. */
.reason {
  margin: 0 0 8px;
  color: var(--txt-error);
}

.grid {
  width: 100%;
}

/* AG Grid's auto-height layout keeps at least 150px of rows, which leaves a gap under a
   table with one to three rows. */
.grid :global(.ag-center-cols-viewport),
.grid :global(.ag-center-cols-container) {
  min-height: 0 !important;
}
</style>
