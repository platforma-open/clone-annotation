<script setup lang="ts">
import type {
  InputForm,
  TableChains,
  TableColumns,
  TableIdentity,
  TableMapping,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  isAminoAcidForm,
  propertyCollisions,
  sharedColumnIssues,
  TABLE_SLOTS,
} from "@platforma-open/milaboratories.clone-annotation.model";
import type { ListOption } from "@platforma-sdk/ui-vue";
import { PlAlert, PlBtnGroup, PlDropdown, PlDropdownMulti } from "@platforma-sdk/ui-vue";
import { computed } from "vue";
import {
  geneColumns,
  propertyColumns,
  sequenceColumns,
  withChains,
  withGene,
  withIdentity,
  withProperties,
  withSequence,
} from "./table_form";

const props = defineProps<{
  form: InputForm;
  columns: TableColumns;
  /** Names the property sheet already uses. */
  sheetProperties: string[];
}>();
const mapping = defineModel<TableMapping>({ required: true });

const IDENTITY_OPTIONS: ListOption<TableIdentity["kind"]>[] = [
  { label: "Sequence ID", value: "name" },
  { label: "Plate and well", value: "well" },
];

const CHAINS_OPTIONS: ListOption<TableChains>[] = [
  { label: "Heavy and light", value: "heavyLight" },
  { label: "Heavy only", value: "heavy" },
  { label: "Light only", value: "light" },
  { label: "One column, detect the chain", value: "detect" },
];

const SLOT_LABELS: Record<TableSlot, string> = {
  heavy: "Heavy chain column",
  light: "Light chain column",
  single: "Sequence column",
};

const GENE_LABELS: Record<TableSlot, string> = {
  heavy: "Heavy ",
  light: "Light ",
  single: "",
};

function options(columns: string[]): ListOption<string>[] {
  return columns.map((c) => ({ label: c, value: c }));
}

const allOptions = computed(() => options(props.columns.headers));
const sequenceOptions = computed(() => options(sequenceColumns(props.columns, props.form)));
const propertyOptions = computed(() => options(propertyColumns(props.columns, mapping.value)));
const geneOptions = computed(() => options(geneColumns(props.columns, mapping.value)));
const slots = computed(() => TABLE_SLOTS[mapping.value.chains]);
// MiXCR calls the genes of a nucleotide table, so only an amino-acid one offers them.
const geneSlots = computed(() =>
  isAminoAcidForm(props.form) ? slots.value.filter((s) => mapping.value.sequences[s]) : [],
);

const identityKind = computed({
  get: () => mapping.value.identity.kind,
  set: (kind) => {
    if (kind !== mapping.value.identity.kind) mapping.value = withIdentity(mapping.value, { kind });
  },
});

const nameColumn = computed({
  get: () => (mapping.value.identity.kind === "name" ? mapping.value.identity.column : undefined),
  set: (column) => {
    mapping.value = withIdentity(mapping.value, { kind: "name", column });
  },
});

/** One column of a plate and well identity. */
function wellField(field: "wellColumn" | "plateColumn") {
  return computed({
    get: () => (mapping.value.identity.kind === "well" ? mapping.value.identity[field] : undefined),
    set: (column: string | undefined) => {
      const { identity } = mapping.value;
      if (identity.kind === "well")
        mapping.value = withIdentity(mapping.value, { ...identity, [field]: column });
    },
  });
}
const wellColumn = wellField("wellColumn");
const plateColumn = wellField("plateColumn");

const chains = computed({
  get: () => mapping.value.chains,
  set: (value) => {
    mapping.value = withChains(mapping.value, value);
  },
});

const properties = computed({
  get: () => mapping.value.properties.map((p) => p.column),
  set: (picked) => {
    mapping.value = withProperties(mapping.value, picked, props.columns);
  },
});

const sharedColumns = computed(() => sharedColumnIssues(mapping.value));
const collisions = computed(() => propertyCollisions(mapping.value, props.sheetProperties));
</script>

<template>
  <div class="fields">
    <PlBtnGroup v-model="identityKind" :options="IDENTITY_OPTIONS" label="Clones are named by">
      <template #tooltip>
        What tells the clones apart. Each name must be on one row only. Choose "Plate and well" to
        see the results on a plate map.
      </template>
    </PlBtnGroup>
    <div class="row">
      <PlDropdown
        v-if="identityKind === 'name'"
        v-model="nameColumn"
        :options="allOptions"
        label="Sequence ID column"
        clearable
        required
      />
      <template v-else>
        <PlDropdown
          v-model="wellColumn"
          :options="allOptions"
          label="Well column"
          clearable
          required
        />
        <PlDropdown
          v-model="plateColumn"
          :options="allOptions"
          label="Plate column (optional)"
          clearable
        />
      </template>
    </div>

    <PlDropdown v-model="chains" :options="CHAINS_OPTIONS" label="Chains" required>
      <template #tooltip>
        Which chains a row holds. Rows with the same sequences become one clone, which keeps all
        their names. A row with one chain of two fails with "Missing chain", unless no row has the
        other chain.
      </template>
    </PlDropdown>
    <div class="row">
      <PlDropdown
        v-for="slot in slots"
        :key="slot"
        :model-value="mapping.sequences[slot]"
        :options="sequenceOptions"
        :label="SLOT_LABELS[slot]"
        clearable
        required
        @update:model-value="(v?: string) => (mapping = withSequence(mapping, slot, v))"
      />
    </div>

    <div v-for="slot in geneSlots" :key="slot" class="row">
      <PlDropdown
        :model-value="mapping.genes?.[slot]?.v"
        :options="geneOptions"
        :label="`${GENE_LABELS[slot]}V gene (optional)`"
        clearable
        @update:model-value="(c?: string) => (mapping = withGene(mapping, slot, 'v', c))"
      >
        <template #tooltip>
          Gene names such as IGHV3-23*01 are taken from the cell, with or without an allele. They
          are not checked against the sequence.
        </template>
      </PlDropdown>
      <PlDropdown
        :model-value="mapping.genes?.[slot]?.j"
        :options="geneOptions"
        :label="`${GENE_LABELS[slot]}J gene (optional)`"
        clearable
        @update:model-value="(c?: string) => (mapping = withGene(mapping, slot, 'j', c))"
      />
    </div>

    <PlDropdownMulti v-model="properties" :options="propertyOptions" label="Properties (optional)">
      <template #tooltip>
        Other columns to carry to the results, such as affinity or expression.
      </template>
    </PlDropdownMulti>
    <PlAlert v-if="sharedColumns.length" type="error" label="One column is selected twice">
      <div v-for="issue in sharedColumns" :key="issue">{{ issue }}.</div>
      <template
        v-if="chains === 'heavyLight' && mapping.sequences.heavy === mapping.sequences.light"
      >
        If one column holds both chains, choose "One column, detect the chain".
      </template>
    </PlAlert>
    <PlAlert v-if="collisions.length" type="error" label="Properties with the same column name">
      <div v-for="names in collisions" :key="names.join()">{{ names.join(", ") }}</div>
      Their names differ only in spaces or punctuation, or the property sheet has the same one. Keep
      one of them.
    </PlAlert>
  </div>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.row {
  display: flex;
  gap: 12px;
}

.row > * {
  flex: 1 1 0;
  min-width: 0;
}
</style>
