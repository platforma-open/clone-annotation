<script setup lang="ts">
import {
  ASSEMBLE_CLONES_BY_OPTIONS,
  DEFAULT_NAME,
  defaultQualityThreshold,
  EXPORT_WELLS_OPTIONS,
  imputationApplies,
  isManyReadsForm,
  NUMBERING_SCHEME_OPTIONS,
  recordCheckKeyFor,
  recordCheckPending,
  SPECIES_OPTIONS,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  PlAlert,
  PlBlockPage,
  PlBtnGhost,
  PlCheckbox,
  PlDropdown,
  PlEditableTitle,
  PlNumberField,
  PlSlideModal,
  PlTooltip,
} from "@platforma-sdk/ui-vue";
import { computed } from "vue";
import { useApp } from "./app";
import FilesTable from "./FilesTable.vue";
import ImportDialog from "./ImportDialog.vue";
import LeadsSettings from "./LeadsSettings.vue";
import PropertiesDialog from "./PropertiesDialog.vue";
import { compilePattern, describeCombined, describeSelection } from "./trace_set";

const app = useApp();

const compiled = computed(() => compilePattern(app.model.data.namePattern ?? ""));

// A combined set shows one row per record, matched on its header; every other
// shape shows one row per file, matched on its path.
const files = computed(() =>
  (app.model.data.fileShape ?? "perFile") === "combined"
    ? describeCombined(app.model.data.fastaHeaders ?? [], compiled.value.pattern)
    : describeSelection(app.model.data.traceFiles ?? [], compiled.value.pattern),
);

// Prerun reads a few files of a "One sequence per file" set and names the first one
// holding a second record. Shown only for the files selected now, so a result from
// before a format or file change does not linger.
const multiRecordFile = computed(() => {
  const result = app.model.outputs.recordCheck;
  const key = recordCheckKeyFor(app.model.data);
  return key !== undefined && result?.key === key ? result.file : undefined;
});

// Run is off until the check is done (the model's args); this says why.
const checkingFiles = computed(() => recordCheckPending(app.model.data));

// A checked file that can't be uploaded (moved, deleted or changed after it was
// picked) fails for good, so the check never runs and Run stays off. Says why,
// instead of "Checking" with no end. The upload error names a missing file's path but
// not a changed file, so the message names neither. Any other error gets one general
// reason: its raw text can be long and means little to the user.
// Imputation fills what lies outside the assembling feature, so a feature that is the
// whole domain leaves it nothing to do and the checkbox is not offered.
const canImpute = computed(() =>
  imputationApplies(app.model.data.form, app.model.data.assembleClonesBy),
);

const imputeGermline = computed({
  get: () => app.model.data.imputeGermline === true,
  set: (value: boolean) => {
    app.model.data.imputeGermline = value;
  },
});

const uploadError = computed(() => {
  const message = app.model.outputErrors.recordCheckImports?.message;
  if (message === undefined) return undefined;
  if (message.includes("MTimeError")) return "a file changed after it was picked";
  if (message.includes("NoFileForUploading")) return "a file is no longer where it was picked from";
  return "a file could not be uploaded";
});
</script>

<template>
  <PlBlockPage>
    <template #title>
      <PlEditableTitle
        v-model="app.model.data.name"
        max-width="600px"
        :placeholder="DEFAULT_NAME"
        :max-length="40"
      />
    </template>

    <template #append>
      <PlBtnGhost
        icon="dna-import"
        data-testid="add-files"
        @click.stop="() => (app.showImportDialog = true)"
      >
        Add Files
      </PlBtnGhost>
      <PlBtnGhost
        icon="table"
        data-testid="add-properties"
        @click.stop="() => (app.showPropertiesDialog = true)"
      >
        Add Properties
      </PlBtnGhost>
      <PlBtnGhost
        icon="settings"
        data-testid="open-settings"
        @click.stop="() => (app.showSettings = true)"
      >
        Settings
      </PlBtnGhost>
    </template>

    <PlAlert
      v-if="checkingFiles && uploadError"
      type="error"
      data-testid="record-check-upload-error"
    >
      The files can't be checked: {{ uploadError }}. Run stays off until the files are imported
      again.
    </PlAlert>
    <PlAlert v-else-if="checkingFiles" type="info" data-testid="record-check-alert">
      Checking the input files. Run is available once the check is done.
    </PlAlert>
    <PlAlert v-else-if="multiRecordFile" type="warn" data-testid="multi-record-alert">
      Some files hold more than one record ({{ multiRecordFile }}). "One sequence per file" format
      might not be the best choice for this data
    </PlAlert>

    <div class="grid-area">
      <FilesTable :files="files" />
    </div>

    <ImportDialog v-if="app.showImportDialog" />
    <PropertiesDialog v-if="app.showPropertiesDialog" />
  </PlBlockPage>

  <PlSlideModal
    v-model="app.showSettings"
    close-on-outside-click
    shadow
    width="40%"
    data-testid="settings-panel"
  >
    <template #title>Settings</template>

    <PlDropdown
      v-model="app.model.data.species"
      :options="SPECIES_OPTIONS"
      :required="true"
      :error="!app.model.data.species ? 'Species is required' : undefined"
      label="Species"
      data-testid="settings-species"
    >
      <template #tooltip>
        The germline library to align against. Regions, chain and translation do not depend on it,
        so material no library covers still annotates.
      </template>
    </PlDropdown>

    <PlDropdown
      v-model="app.model.data.numberingScheme"
      :options="NUMBERING_SCHEME_OPTIONS"
      :required="true"
      :error="!app.model.data.numberingScheme ? 'Numbering scheme is required' : undefined"
      label="Numbering scheme"
      data-testid="settings-numbering-scheme"
    >
      <template #tooltip>
        Where the framework and CDR boundaries fall. The three conventions draw them differently, so
        pick the one your data and collaborators use.
      </template>
    </PlDropdown>

    <PlDropdown
      v-model="app.model.data.assembleClonesBy"
      :options="ASSEMBLE_CLONES_BY_OPTIONS"
      :required="true"
      :error="!app.model.data.assembleClonesBy ? 'Assembling feature is required' : undefined"
      label="Assemble clones by"
      data-testid="settings-assemble-clones-by"
    >
      <template #tooltip>
        The part two wells must share, letter for letter, to count as one clone. The whole domain is
        the strictest choice: a well whose read stopped early then becomes a clone of its own. A
        shorter feature holds such wells together.
      </template>
    </PlDropdown>

    <PlCheckbox v-if="canImpute" v-model="imputeGermline">
      Impute non-covered parts
      <PlTooltip class="info" position="top">
        <template #tooltip>
          Completes the whole domain where the read did not reach it, outside the assembling
          feature. The letters come from the declared reference where the clone matches one, and
          from the germline of its V and J genes otherwise. They are written in lower case, because
          they were not read, and they never take part in clone identity.
        </template>
      </PlTooltip>
    </PlCheckbox>

    <PlNumberField
      v-model="app.model.data.qualityThreshold"
      label="Quality threshold"
      data-testid="settings-quality-threshold"
      :min-value="0"
      :max-value="60"
      :placeholder="String(defaultQualityThreshold(app.model.data.form))"
    >
      <template #tooltip>
        <template v-if="isManyReadsForm(app.model.data.form)">
          Reads whose mean quality is below this are dropped before they are grouped. At 10, the
          default cut-off, it allows about 1 error in 10 bases. Raise it to keep only better reads,
          or set 0 to keep every read.
        </template>
        <template v-else>
          The error rate allowed in the part of each read that is kept. At 20, the default, that is
          about 1 error in 100 bases. The block cuts off the read ends and keeps the stretch that
          stays within this rate. Raise it for fewer errors, or lower it to keep longer reads.
        </template>
      </template>
    </PlNumberField>

    <PlDropdown
      v-model="app.model.data.exportWells"
      :options="EXPORT_WELLS_OPTIONS"
      :required="true"
      :error="!app.model.data.exportWells ? 'Export is required' : undefined"
      label="Export"
      data-testid="settings-export-wells"
    >
      <template #tooltip>
        Which wells to pass on to the next blocks, based on their verdict in Plate View.
      </template>
    </PlDropdown>

    <LeadsSettings />
  </PlSlideModal>
</template>

<style scoped>
.grid-area {
  flex: 1;
  min-height: 300px;
}
</style>
