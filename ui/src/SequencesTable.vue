<script setup lang="ts">
import type { SequenceConsensuses } from "@platforma-open/milaboratories.clone-annotation.model";
import { isManyReadsForm } from "@platforma-open/milaboratories.clone-annotation.model";
import type { PlAgDataTableV2Row } from "@platforma-sdk/ui-vue";
import {
  PlAgTextAndButtonCell,
  PlDataTableV2,
  ReactiveFileContent,
  usePlDataTableSettingsV2,
} from "@platforma-sdk/ui-vue";
import type { CellRendererSelectorFunc, ICellRendererParams } from "ag-grid-enterprise";
import { computed, ref } from "vue";
import { useApp } from "./app";
import ConsensusPanel from "./ConsensusPanel.vue";

const app = useApp();

const tableSettings = usePlDataTableSettingsV2({
  model: () => app.model.outputs.sequencesTable,
});

// A many-reads set (nanopore): a row opens its well's consensuses, from the open
// button in the first column or by double-click.
const isManyReads = computed(() => isManyReadsForm(app.model.data.form));
const reactiveFileContent = ReactiveFileContent.useGlobal();
const consensuses = computed(
  () =>
    reactiveFileContent.getContentJson<SequenceConsensuses[]>(
      app.model.outputs.consensusesFile?.handle,
    )?.value,
);
const panelOpen = ref(false);
const panelTitle = ref("");
const panelEntries = ref<SequenceConsensuses[]>([]);

// The same key annotate.py gives a sequence: plate, well, declared chain, and the side
// tag when it has one.
function sequenceKeyOf(entry: SequenceConsensuses): string {
  const parts = [entry.plate, entry.well, entry.declaredChain];
  if (entry.sideTag) parts.push(entry.sideTag);
  return parts.join("|");
}

// The row's axis values; the sequence key is the only axis.
function openPanel(key?: readonly unknown[]) {
  if (!isManyReads.value) return;
  const entries = consensuses.value ?? [];
  const row = entries.find((e) => sequenceKeyOf(e) === String(key?.[0]));
  if (!row) return;
  // With a chain in the file names, the row is one file (well and named chain) and the
  // panel shows that file only; without one, the well's pooled sides.
  panelEntries.value = entries.filter(
    (e) => e.plate === row.plate && e.well === row.well && e.declaredChain === row.declaredChain,
  );
  const where = [row.plate, row.well].filter(Boolean).join(" ");
  panelTitle.value = row.declaredChain
    ? `Consensuses of ${where}, files named ${row.declaredChain}`
    : `Consensuses of ${where}`;
  panelOpen.value = true;
}

// The open button sits in the first visible column, as the clustering blocks show it,
// without showing the hidden sequence-key axis.
const ROW_NUMBER_COLUMN = '"##RowNumberColumnId##"';

const cellRendererSelector = computed(
  (): CellRendererSelectorFunc<PlAgDataTableV2Row> | undefined =>
    isManyReads.value
      ? (params) => {
          const first = params.api
            .getAllDisplayedColumns()
            .find((c) => c.getColId() !== ROW_NUMBER_COLUMN);
          if (!first || params.column?.getColId() !== first.getColId()) return undefined;
          return {
            component: PlAgTextAndButtonCell,
            params: {
              invokeRowsOnDoubleClick: false,
              onClick: (p: ICellRendererParams<PlAgDataTableV2Row>) => openPanel(p.data?.axesKey),
            },
          };
        }
      : undefined,
);
</script>

<template>
  <PlDataTableV2
    v-model="app.model.data.sequenceTableState"
    :settings="tableSettings"
    :cell-renderer-selector="cellRendererSelector"
    show-export-button
    not-ready-text="Run the block to read the sequences."
    no-rows-text="No sequences."
    @row-double-clicked="openPanel"
  />
  <ConsensusPanel
    v-if="isManyReads"
    v-model="panelOpen"
    :title="panelTitle"
    :entries="panelEntries"
  />
</template>
