<script setup>
import { reactive, ref } from 'vue'
import Sheet from './Sheet.vue'
import FieldInput from './base/FieldInput.vue'
import Checkbox from './base/Checkbox.vue'
import AppButton from './base/AppButton.vue'
import DragBar from './base/DragBar.vue'
import { useI18n } from '../composables/useI18n.js'

const props = defineProps({
  isNew: { type: Boolean, default: false },
  initialName: { type: String, default: '' },
  lamps: { type: Array, required: true }, // [{ service, name, x }], x null = not in the area
})
const emit = defineEmits(['save', 'cancel', 'delete'])

const { t } = useI18n()

const name = ref(props.initialName || 'Lumen')
// x is -1 (left edge of the screen) .. +1 (right edge); the slider works in 0..100.
const rows = reactive(props.lamps.map((l) => ({ ...l, selected: l.x !== null, pct: Math.round(((l.x ?? 0) + 1) * 50) })))

function save() {
  const members = rows.filter((r) => r.selected).map((r) => ({ service: r.service, x: r.pct / 50 - 1 }))
  emit('save', { name: name.value.trim() || 'Lumen', members })
}
</script>

<template>
  <Sheet @close="emit('cancel')">
    <div class="title">{{ isNew ? t('ent_new_title') : t('edit_group_title_fmt', { name: initialName }) }}</div>
    <div class="hint">{{ t('ent_hint') }}</div>

    <div class="field-block">
      <label class="field-label">{{ t('name') }}</label>
      <FieldInput v-model="name" :placeholder="t('name')" />
    </div>

    <div class="field-block">
      <div class="field-label lamps-head">
        <span>{{ t('ent_lamps_label') }}</span>
        <span class="ends">{{ t('ent_left') }} &larr;&rarr; {{ t('ent_right') }}</span>
      </div>
      <div class="member-list">
        <div v-for="r in rows" :key="r.service" class="member-row" :class="{ selected: r.selected }" @click="r.selected = !r.selected">
          <Checkbox :model-value="r.selected" @click.stop @update:model-value="r.selected = $event" />
          <span class="member-name">{{ r.name }}</span>
          <!-- A position, not an amount: a knob on the track rather than a fill. -->
          <div v-if="r.selected" class="position" @click.stop>
            <DragBar v-model="r.pct" fill="transparent" height="8px" radius="4px" />
            <span class="knob" :style="{ left: r.pct + '%' }" />
          </div>
        </div>
      </div>
    </div>

    <div class="footer">
      <AppButton v-if="!isNew" variant="danger" @click="emit('delete')">{{ t('delete_btn') }}</AppButton>
      <div class="spacer" />
      <AppButton variant="pill" @click="emit('cancel')">{{ t('cancel') }}</AppButton>
      <AppButton variant="accent" @click="save">{{ t('save') }}</AppButton>
    </div>
  </Sheet>
</template>

<style scoped>
.title {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink);
}
.hint {
  font-size: 11px;
  color: var(--ink-4);
  text-wrap: pretty;
}
.field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field-label {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  letter-spacing: 0.12em;
  color: var(--ink-4);
}
.lamps-head {
  display: flex;
  justify-content: space-between;
}
.member-list {
  max-height: 280px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.member-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--row-off);
  cursor: pointer;
}
.member-row.selected {
  background: var(--pill);
}
.member-name {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.position {
  flex: 0 0 45%;
  position: relative;
  margin: 0 7px;
  cursor: default;
}
.knob {
  position: absolute;
  top: 50%;
  width: 14px;
  height: 14px;
  border-radius: 7px;
  background: var(--accent);
  transform: translate(-50%, -50%);
  pointer-events: none;
}
.footer {
  display: flex;
  align-items: center;
  gap: 8px;
}
.spacer {
  flex: 1;
}
</style>
