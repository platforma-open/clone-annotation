<script setup lang="ts">
import type {
  ImportFileHandle,
  PropertyType,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { getFilePathFromHandle } from "@platforma-open/milaboratories.clone-annotation.model";
import type { ListOption } from "@platforma-sdk/ui-vue";
import {
  PlAlert,
  PlBtnGhost,
  PlBtnPrimary,
  PlDialogModal,
  PlDropdown,
  PlFileDialog,
  PlLogView,
  ReactiveFileContent,
} from "@platforma-sdk/ui-vue";
import { computed, reactive, watch } from "vue";
import { useApp } from "./app";
import {
  buildProperties,
  duplicateKeyCount,
  guessIdentityColumn,
  guessPlateColumn,
  guessType,
  guessWellColumn,
} from "./properties";
import type { Sheet } from "./sheet";
import { readSheet } from "./sheet";
import { compilePattern } from "./trace_set";

const app = useApp();

// A name-keyed set (a FASTA header or a per-file id, no well) identifies a clone
// by its record id, not a plate and well. The sheet then maps on that id column,
// and there is no plate to map.
const pattern = computed(
  () => compilePattern(app.model.data.namePattern ?? "", app.model.data.receptor).pattern,
);
const identityIsName = computed(() => pattern.value?.identityIsName ?? false);
const idLabel = computed(() => (identityIsName.value ? "Sequence ID" : "Well"));
// A plate is mapped only when the files carry one. With no plate token the clone
// is keyed on its within-file id alone, so a plate column would never match.
const hasPlate = computed(() => pattern.value?.hasPlate ?? false);
const reactiveFileContent = ReactiveFileContent.useGlobal();

/** What one column of the sheet does: become a property of that type, or stay out. */
type Action = PropertyType | "ignore";

const IGNORE: Action = "ignore";

const ACTION_OPTIONS: ListOption<Action>[] = [
  { value: "Double", label: "Number" },
  { value: "Long", label: "Whole number" },
  { value: "String", label: "Text" },
  { value: IGNORE, label: "Do not import" },
];

const draft = reactive({
  filePickerOpen: app.model.data.propertyFile === undefined,
  formOpen: app.model.data.propertyFile !== undefined,
  plateColumn: app.model.data.propertyMapping?.plateColumn ?? "",
  wellColumn: app.model.data.propertyMapping?.wellColumn ?? "",
  actions: {} as Record<string, Action>,
  /** The saved choices apply until another file is picked. */
  fromSaved: app.model.data.propertyFile !== undefined,
});

// The file goes into the block data on pick, because that is what lets the
// sheet be read. Leaving without Import puts the previous file back.
const previousFile = app.model.data.propertyFile;
let imported = false;

watch(
  () => draft.filePickerOpen || draft.formOpen,
  (anyOpen) => {
    if (anyOpen) return;
    if (!imported) app.model.data.propertyFile = previousFile;
    app.showPropertiesDialog = false;
  },
);

const bytes = computed(() => {
  const handle = app.model.outputs.propertyFileContent;
  return handle ? reactiveFileContent.getContentBytes(handle.handle)?.value : undefined;
});

const fileName = computed(() => {
  const handle = app.model.data.propertyFile;
  return handle ? getFilePathFromHandle(handle) : undefined;
});

const sheet = computed(() => (bytes.value ? readSheet(bytes.value, fileName.value) : undefined));

/**
 * Each column starts from what was saved for it, and is guessed only where
 * nothing was: a new sheet, or a column the saved sheet did not have. A guess
 * is a starting point the scientist corrects, never a decision: a guess that
 * cannot be overridden is the thing R23 forbids.
 */
watch(
  sheet,
  (s) => {
    if (!s) return;
    if (draft.wellColumn === "")
      draft.wellColumn = (identityIsName.value ? guessIdentityColumn(s) : guessWellColumn(s)) ?? "";
    if (hasPlate.value && draft.plateColumn === "")
      draft.plateColumn = guessPlateColumn(s, draft.wellColumn) ?? "";
    const savedTypes = new Map(
      draft.fromSaved ? app.model.data.properties.map((p) => [p.name, p.type]) : [],
    );
    const chosen = draft.fromSaved ? app.model.data.propertyMapping?.propertyColumns : undefined;
    for (const c of s.columns) {
      if (draft.actions[c] !== undefined) continue;
      const saved = savedTypes.get(c);
      if (saved !== undefined) draft.actions[c] = saved;
      else if (chosen !== undefined && !chosen.includes(c)) draft.actions[c] = IGNORE;
      else draft.actions[c] = guessColumnType(s, c);
    }
  },
  { immediate: true },
);

function guessColumnType(s: Sheet, column: string): PropertyType {
  return guessType(s.rows.map((r) => r[column] ?? "").filter((v) => v !== ""));
}

const columnOptions = computed<ListOption<string>[]>(() =>
  (sheet.value?.columns ?? []).map((c) => ({ value: c, label: c })),
);

/** Columns the scientist chooses an action for: everything but the identifiers. */
const mappableColumns = computed(() =>
  (sheet.value?.columns ?? []).filter(
    (c) => c !== draft.wellColumn && (!hasPlate.value || c !== draft.plateColumn),
  ),
);

const carried = computed(() => mappableColumns.value.filter((c) => draft.actions[c] !== IGNORE));

const canSave = computed(() => draft.wellColumn !== "" && carried.value.length > 0);

const duplicates = computed(() => {
  const s = sheet.value;
  if (!s || draft.wellColumn === "") return 0;
  return duplicateKeyCount(s, {
    plateColumn: hasPlate.value ? draft.plateColumn || undefined : undefined,
    wellColumn: draft.wellColumn,
    propertyColumns: [],
    types: {},
    identityIsName: identityIsName.value,
    plateInKey: hasPlate.value,
  });
});

const rowsWithoutWell = computed(() => {
  const s = sheet.value;
  if (!s || draft.wellColumn === "") return 0;
  return s.rows.filter((r) => r[draft.wellColumn] === undefined).length;
});

const summary = computed(() => {
  const s = sheet.value;
  if (!s) return "";
  const skipped = mappableColumns.value.length - carried.value.length;
  let text = `Rows: ${s.rows.length}\n`;
  text += `Sheet columns: ${s.columns.length}`;
  text += ` (${carried.value.length} carried as properties, ${skipped} skipped)\n`;
  text += hasPlate.value
    ? `Plate: ${draft.plateColumn || "one plate for the whole sheet"}`
    : `Keyed on: ${draft.wellColumn || idLabel.value.toLowerCase()}`;
  return text;
});

function pickFile(handles: ImportFileHandle[]) {
  const file = handles[0];
  if (!file) return;
  if (file !== app.model.data.propertyFile) {
    // Another sheet: nothing chosen for the last one carries over.
    draft.fromSaved = false;
    draft.plateColumn = "";
    draft.wellColumn = "";
    draft.actions = {};
  }
  app.model.data.propertyFile = file;
  draft.formOpen = true;
}

function save() {
  const s = sheet.value;
  if (!s) return;
  const types: Record<string, PropertyType> = {};
  for (const c of carried.value) types[c] = draft.actions[c] as PropertyType;
  const mapping = {
    plateColumn: hasPlate.value ? draft.plateColumn || undefined : undefined,
    wellColumn: draft.wellColumn,
    propertyColumns: carried.value,
    types,
    identityIsName: identityIsName.value,
    plateInKey: hasPlate.value,
  };
  app.model.data.propertyMapping = mapping;
  // The file is parsed once, here. What reaches the workflow is the mapped
  // result, as samples-and-data does with its metadata columns.
  app.model.data.properties = buildProperties(s, mapping);
  imported = true;
  draft.formOpen = false;
}
</script>

<template>
  <PlDialogModal
    v-model="draft.formOpen"
    width="60%"
    :close-on-outside-click="false"
    data-testid="properties-dialog"
  >
    <template #title>Import properties</template>

    <p v-if="!sheet" class="waiting">Reading the sheet…</p>

    <template v-else>
      <PlDropdown
        v-model="draft.wellColumn"
        :label="`${idLabel} column`"
        :placeholder="`Which column holds the ${idLabel.toLowerCase()}`"
        :options="columnOptions"
      />

      <PlDropdown
        v-if="hasPlate"
        v-model="draft.plateColumn"
        label="Plate column"
        placeholder="Leave empty if the sheet covers one plate"
        :options="columnOptions"
        clearable
      />

      <PlDropdown
        v-for="column in mappableColumns"
        :key="column"
        v-model="draft.actions[column]"
        :label="column"
        :options="ACTION_OPTIONS"
      />

      <PlAlert v-if="duplicates > 0" type="warn" icon>
        {{ duplicates }} row(s) land on {{ identityIsName ? "an id" : "a well" }} another row
        already claimed. The last one wins, so the earlier readings are lost.
        <template v-if="hasPlate">
          Add a plate column if the sheet covers more than one plate.
        </template>
      </PlAlert>
      <PlAlert v-if="rowsWithoutWell > 0" type="warn" icon>
        {{ rowsWithoutWell }} row(s) name no {{ idLabel.toLowerCase() }} and reach no clone.
      </PlAlert>

      <PlLogView :value="summary" label="Import information" />
    </template>

    <template #actions>
      <PlBtnPrimary :disabled="!canSave" @click="save">Import</PlBtnPrimary>
      <PlBtnGhost @click.stop="() => (draft.filePickerOpen = true)">Choose another file</PlBtnGhost>
      <PlBtnGhost @click.stop="() => (draft.formOpen = false)">Cancel</PlBtnGhost>
    </template>
  </PlDialogModal>

  <PlFileDialog
    v-model="draft.filePickerOpen"
    :extensions="['csv', 'tsv', 'xlsx', 'xls']"
    title="Select a sheet of measurements"
    @import:files="(e) => pickFile(e.files)"
  />
</template>

<style scoped>
.waiting {
  margin: 0 0 12px;
  font-size: 12px;
  opacity: 0.75;
}
</style>
