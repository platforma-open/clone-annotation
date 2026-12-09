<script setup lang="ts">
import type {
  Lead,
  LeadField,
  RegionPiece,
  RegionRow,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  DOWNSTREAM,
  LINKER,
  regionsIssue,
  UPSTREAM,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { PlBtnGhost, PlNumberField, PlTextField } from "@platforma-sdk/ui-vue";
import { computed, ref } from "vue";
import { translateDNA } from "./translate";

const props = defineProps<{
  lead: Lead;
  field: LeadField;
  label: string;
  /** The part's cleaned nucleotide sequence. */
  sequence: string;
  /** ANARCI's borders for this part, from prerun, when there are any. */
  detected?: RegionRow[];
}>();

const rows = computed<RegionRow[]>(() => props.lead.regions?.[props.field] ?? []);
// The reading frame of the domain: the bases before FR1 set it.
const frame = computed(() => (rows.value[0]?.name === UPSTREAM ? rows.value[0].length % 3 : 0));
const issue = computed(() =>
  regionsIssue(props.label, props.field, rows.value, props.sequence.length),
);

type Shown = { begin: number; end: number; aa: string; inFrame: boolean };

function show(begin: number, length: number): Shown {
  const end = begin + length;
  const inFrame = (begin - frame.value) % 3 === 0 && length % 3 === 0;
  return { begin, end, inFrame, aa: inFrame ? translateDNA(props.sequence.slice(begin, end)) : "" };
}

const view = computed(() => {
  let at = 0;
  return rows.value.map((row) => {
    const own = show(at, row.length);
    let inner = at;
    const children = (row.children ?? []).map((c) => {
      const s = show(inner, c.length);
      inner += c.length;
      return s;
    });
    at += row.length;
    return { own, children };
  });
});

const total = computed(() => rows.value.reduce((s, r) => s + r.length, 0));

function setRows(next: RegionRow[]) {
  props.lead.regions = { ...(props.lead.regions ?? {}), [props.field]: next };
}

function setLength(i: number, length: number | undefined) {
  setRows(rows.value.map((r, k) => (k === i ? { ...r, length: length ?? 0 } : r)));
}

function setChildren(i: number, children: RegionPiece[]) {
  setRows(
    rows.value.map((r, k) =>
      k === i ? { ...r, children: children.length > 0 ? children : undefined } : r,
    ),
  );
}

function divide(i: number) {
  const row = rows.value[i];
  setChildren(i, [{ name: `${row.name.replace(/^[HL]_/, "")}_part`, length: row.length }]);
}

function addChild(i: number) {
  const children = rows.value[i].children ?? [];
  setChildren(i, [...children, { name: `part${children.length + 1}`, length: 0 }]);
}

function setChild(i: number, j: number, change: Partial<RegionPiece>) {
  const children = (rows.value[i].children ?? []).map((c, k) =>
    k === j ? { ...c, ...change } : c,
  );
  setChildren(i, children);
}

function removeChild(i: number, j: number) {
  setChildren(
    i,
    (rows.value[i].children ?? []).filter((_, k) => k !== j),
  );
}

function fillFromAnarci() {
  if (props.detected) setRows(props.detected.map((r) => ({ name: r.name, length: r.length })));
}

const isFlank = (name: string) => name === UPSTREAM || name === DOWNSTREAM || name === LINKER;

const matches = computed(() => total.value === props.sequence.length);

// Folded by the user only; a table with a problem stays open so the problem shows.
const folded = ref(false);
const open = computed(() => !folded.value || issue.value !== undefined);
</script>

<template>
  <div class="regions">
    <div class="regions__head">
      <PlBtnGhost
        :icon="open ? 'chevron-down' : 'chevron-right'"
        class="regions__toggle"
        @click.prevent="folded = !folded"
      />
      <span class="regions__title">{{ label }} regions</span>
      <span class="regions__len" :class="{ 'regions__len--off': !matches }">
        {{ total }} of {{ sequence.length }}&nbsp;nt
      </span>
      <PlBtnGhost v-if="detected" @click.prevent="fillFromAnarci">Reset to defaults</PlBtnGhost>
    </div>
    <template v-if="open">
      <div v-for="(row, i) in rows" :key="row.name" class="region">
        <div class="region__line">
          <span class="region__name">{{ row.name }}</span>
          <PlNumberField
            class="region__length"
            :model-value="row.length"
            :min-value="0"
            disable-steps
            @update:model-value="(v) => setLength(i, v)"
          />
          <span class="region__span">{{ view[i].own.begin }}–{{ view[i].own.end }}</span>
          <span
            class="region__aa"
            :class="{ 'region__aa--off': row.length > 0 && !view[i].own.inFrame }"
          >
            {{ row.length === 0 ? "" : view[i].own.inFrame ? view[i].own.aa : "out of frame" }}
          </span>
          <button
            v-if="!isFlank(row.name) && !row.children?.length"
            type="button"
            class="region__divide"
            @click.prevent="divide(i)"
          >
            Divide
          </button>
        </div>
        <div v-if="row.children?.length" class="region__children">
          <div v-for="(child, j) in row.children" :key="j" class="region__line region__line--child">
            <PlTextField
              class="region__child-name"
              :model-value="child.name"
              placeholder="sub-region name"
              @update:model-value="(v) => setChild(i, j, { name: v })"
            />
            <PlNumberField
              class="region__length"
              :model-value="child.length"
              :min-value="0"
              disable-steps
              @update:model-value="(v) => setChild(i, j, { length: v ?? 0 })"
            />
            <span class="region__span">
              {{ view[i].children[j].begin }}–{{ view[i].children[j].end }}
            </span>
            <span
              class="region__aa"
              :class="{ 'region__aa--off': child.length > 0 && !view[i].children[j].inFrame }"
            >
              {{
                child.length === 0
                  ? ""
                  : view[i].children[j].inFrame
                    ? view[i].children[j].aa
                    : "out of frame"
              }}
            </span>
            <PlBtnGhost icon="delete-bin" @click.prevent="removeChild(i, j)" />
          </div>
          <button type="button" class="region__add" @click.prevent="addChild(i)">
            + Add sub-region
          </button>
        </div>
      </div>
      <div v-if="issue" class="regions__issue">{{ issue }}</div>
    </template>
  </div>
</template>

<style scoped>
/* Compact fields: the table holds one row per region, so the standard 40px controls
   made a single VH table fill the panel. */
.regions {
  --control-height: 28px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.regions :deep(.pl-number-field__main-wrapper) {
  height: 28px;
}
.regions__head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.regions__title {
  font-weight: 600;
}
.regions__len {
  color: var(--txt-03);
  font-size: 12px;
}
.regions__len--off {
  color: var(--txt-error);
  font-weight: 600;
}
.region__line {
  display: grid;
  grid-template-columns: 96px 72px 64px minmax(0, 1fr) auto;
  align-items: center;
  column-gap: 8px;
  min-height: 30px;
}
.region__line--child {
  grid-template-columns: 160px 72px 64px minmax(0, 1fr) auto;
}
.region__span {
  color: var(--txt-03);
  font-size: 12px;
  white-space: nowrap;
}
.region__aa {
  min-width: 0;
  font-family: monospace;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.region__aa--off {
  color: var(--txt-03);
  font-style: italic;
}
.region__child-name {
  min-width: 0;
}
/* One quiet action per row, shown where the pointer is, instead of a button on every row. */
.region__divide,
.region__add {
  border: none;
  background: none;
  padding: 0 4px;
  color: var(--txt-link, var(--txt-01));
  font-size: 12px;
  cursor: pointer;
}
.region__divide {
  visibility: hidden;
}
.region:hover .region__divide,
.region__divide:focus-visible {
  visibility: visible;
}
.region__add {
  justify-self: start;
  align-self: flex-start;
}
.region__children {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-left: 16px;
}
.regions__issue {
  color: var(--txt-error);
  font-size: 12px;
}
</style>
