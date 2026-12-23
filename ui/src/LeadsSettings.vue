<script setup lang="ts">
import type {
  Lead,
  LeadField,
  LeadForm,
  RegionRow,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  cleanLeadSequence,
  isTcr,
  LEAD_FORM_OPTIONS,
  leadIssue,
  leadParts,
  regionRowNames,
  SCFV_ORDER_OPTIONS,
  scfvHeavyFirst,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  PlAccordionSection,
  PlAlert,
  PlBtnGhost,
  PlBtnGroup,
  PlBtnSecondary,
  PlCheckbox,
  PlTextArea,
  PlTextField,
  PlTooltip,
} from "@platforma-sdk/ui-vue";
import RegionTable from "./RegionTable.vue";
import { computed, ref } from "vue";
import { useApp } from "./app";

const app = useApp();

// Projects saved before leads existed migrate to an empty list; the fallback only
// covers the moment before the migrated data arrives.
const leads = computed<Lead[]>(() => app.model.data.leads ?? []);
const aminoAcid = computed(() => app.model.data.form === "fastaAa");
const tcr = computed(() => isTcr(app.model.data.receptor));

// Open when there is something to show, so a set with references does not hide it, and a
// set without one does not take up the panel. Read on every render, not once: a saved
// project has no leads for the moment before its data arrives, and a section that settled
// on that moment would stay shut over a reference the scientist has already entered.
const openedByUser = ref<boolean | undefined>(undefined);
const sectionOpen = computed({
  get: () => openedByUser.value ?? leads.value.length > 0,
  set: (on: boolean) => (openedByUser.value = on),
});

function addLead() {
  app.model.data.leads = [
    ...leads.value,
    { name: `Reference ${leads.value.length + 1}`, form: "chains", vh: "", vl: "" },
  ];
}

function removeLead(index: number) {
  app.model.data.leads = leads.value.filter((_, i) => i !== index);
}

const autoDetect = computed(() => app.model.data.autoDetectRegions !== false);

/** ANARCI's result for one part, from prerun: its borders, or why auto-detection stops. */
function detected(lead: Lead, label: string) {
  return app.model.outputs.referenceRegions?.[`${lead.name.trim()}|${label}`];
}

/** Rows to start a part's table from: ANARCI's borders, or the bare rows with the whole
 * sequence left in Downstream for the user to share out. */
function startingRows(lead: Lead, field: LeadField, label: string): RegionRow[] {
  const found = detected(lead, label)?.regions;
  if (found) return found.map((r) => ({ name: r.name, length: r.length }));
  const length = cleanLeadSequence(lead[field]).length;
  const names = regionRowNames(field, heavyFirst(lead, field));
  return names.map((name, i) => ({ name, length: i === names.length - 1 ? length : 0 }));
}

// The order an scFv table is built in, before it exists. Once it does, the rows carry it.
const pendingOrder = ref<Record<string, boolean>>({});

function orderKey(lead: Lead, field: LeadField) {
  return `${lead.name}|${field}`;
}

function heavyFirst(lead: Lead, field: LeadField): boolean {
  return scfvHeavyFirst(lead.regions?.[field]) ?? pendingOrder.value[orderKey(lead, field)] ?? true;
}

/** Light-first scFvs exist, and a hand-built table starts heavy-first, so the order has to
 * be switchable. The lengths belong to positions, not to labels, so only the labels swap:
 * borders already typed in survive. */
function setHeavyFirst(lead: Lead, field: LeadField, on: boolean) {
  pendingOrder.value = { ...pendingOrder.value, [orderKey(lead, field)]: on };
  const rows = lead.regions?.[field];
  if (!rows?.length) return;
  const names = regionRowNames(field, on);
  lead.regions = {
    ...(lead.regions ?? {}),
    [field]: rows.map((r, i) => ({ ...r, name: names[i] ?? r.name })),
  };
}

// Switching auto-detection off fills each empty table once, on the user's click, so a
// table the scientist already edited is never overwritten.
function setAutoDetect(on: boolean) {
  app.model.data.autoDetectRegions = on;
  if (on) return;
  for (const lead of leads.value) {
    for (const part of leadParts(lead)) {
      if (!cleanLeadSequence(lead[part.field]) || lead.regions?.[part.field]?.length) continue;
      lead.regions = {
        ...(lead.regions ?? {}),
        [part.field]: startingRows(lead, part.field, part.label),
      };
    }
  }
}

function sequenceLabel(label: string, required: boolean) {
  return `${label} (nucleotide${required ? "" : ", optional"})`;
}
</script>

<template>
  <PlAccordionSection v-model="sectionOpen" label="References">
    <PlAlert v-if="tcr" type="info" :icon="true">
      References are antibody sequences, so a T-cell receptor set is annotated against germline
      only.
    </PlAlert>
    <PlAlert v-else-if="aminoAcid" type="info" :icon="true">
      Reference comparison needs nucleotide sequences, so an amino-acid set is annotated against
      germline only.
    </PlAlert>

    <template v-else>
      <PlCheckbox :model-value="autoDetect" @update:model-value="setAutoDetect">
        Auto-detect regions (ANARCI)
        <PlTooltip class="info" position="top">
          <template #tooltip>
            Finds the FR and CDR regions of each reference for you, the way the reads are numbered.
            If a reference cannot be numbered to FR4, as with a long insert in a CDR, the run stops
            with a message: turn this off and set the regions by hand. The tables start from what
            ANARCI found.
          </template>
        </PlTooltip>
      </PlCheckbox>

      <div v-for="(lead, index) in leads" :key="index" class="lead">
        <div class="lead-head">
          <PlTextField
            v-model="lead.name"
            label="Reference name"
            :error="leadIssue(lead, !autoDetect)"
          >
            <template #tooltip>
              Each clone is also compared to the reference it matches best. This name labels that
              reference in the results.
            </template>
          </PlTextField>
          <PlBtnGhost icon="delete-bin" @click="removeLead(index)" />
        </div>
        <PlBtnGroup
          :model-value="lead.form ?? 'chains'"
          :options="LEAD_FORM_OPTIONS"
          @update:model-value="(form: LeadForm) => (lead.form = form)"
        />
        <template v-for="part in leadParts(lead)" :key="part.field">
          <PlTextArea
            v-model="lead[part.field]"
            :label="sequenceLabel(part.label, part.required)"
            :rows="4"
          >
            <template #tooltip>
              Paste the nucleotide sequence of the variable domain only. A read must cover the whole
              sequence for the clone to be compared against it.
            </template>
          </PlTextArea>
          <PlAlert v-if="autoDetect && detected(lead, part.label)?.error" type="warn" :icon="true">
            {{ part.label }}: {{ detected(lead, part.label)?.error }}. The run will stop. Turn off
            auto-detection to set its regions by hand.
          </PlAlert>
          <template v-if="!autoDetect && cleanLeadSequence(lead[part.field])">
            <PlBtnGroup
              v-if="part.field === 'scfv' && !detected(lead, part.label)?.regions"
              :model-value="heavyFirst(lead, part.field)"
              :options="SCFV_ORDER_OPTIONS"
              label="Domain order"
              @update:model-value="(on: boolean) => setHeavyFirst(lead, part.field, on)"
            >
              <template #tooltip>
                Which domain the construct reads first. The region names follow it, so set it before
                typing the borders. Changing it renames the rows and keeps the lengths.
              </template>
            </PlBtnGroup>
            <RegionTable
              v-if="lead.regions?.[part.field]?.length"
              :lead="lead"
              :field="part.field"
              :label="part.label"
              :sequence="cleanLeadSequence(lead[part.field])"
              :detected="detected(lead, part.label)?.regions"
            />
            <PlBtnGhost
              v-else
              @click.prevent="
                lead.regions = {
                  ...(lead.regions ?? {}),
                  [part.field]: startingRows(lead, part.field, part.label),
                }
              "
            >
              Set {{ part.label }} regions
            </PlBtnGhost>
          </template>
        </template>
      </div>

      <PlBtnSecondary icon="add" @click="addLead">Add reference</PlBtnSecondary>
    </template>
  </PlAccordionSection>
</template>

<style scoped>
.lead {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
  border: 1px solid var(--border-color-div-grey);
  border-radius: 6px;
}
.lead-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.lead-head > :first-child {
  flex: 1;
}
/* A textarea's top padding scrolls away with its content, so a scrolled sequence runs under
   the floating label. A transparent top border holds the same gap and never scrolls. */
.lead :deep(.ui-text-area textarea) {
  padding-top: 0;
  border-top: 10px solid transparent;
}
/* The group capitalises its options, which turns "scFv" into "ScFv". */
.lead :deep(.pl-btn-group__option) {
  text-transform: none;
}
</style>
