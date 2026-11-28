<template>
  <section class="page" data-module="pickup_grant">
    <header class="page-head">
      <div>
        <h2>代提核准（一次性出库资格）</h2>
        <p class="page-desc">
          临时换司机时，按当次发运、代提人、提货范围和有效时段登记一次性出库资格，
          成品仓储凭资格办理交接；资格只覆盖发运单列的仓位和箱数，撤回不扣库、交接不回滚。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-grant" type="button" @click="openGrant">
          登记出库资格
        </button>
        <button class="btn" type="button" @click="reload">刷新台账</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">发运单</span>
        <strong class="stat-value">{{ view?.登记编号 ?? `#${shipmentId}` }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">交接状态 / 已交接箱数</span>
        <strong class="stat-value">{{ view?.交接状态 ?? '—' }} / {{ view?.已交接箱数 ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">剩余可交（仓位:箱）</span>
        <strong class="stat-value">{{ formatScope(view?.剩余可交) }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">仓储现场库存</span>
        <strong class="stat-value">{{ formatScope(view?.仓储现场库存) }}</strong>
      </article>
    </div>

    <div class="filter-bar">
      <label class="filter-item">
        <span>发运单 ID</span>
        <input v-model.number="shipmentId" data-testid="shipment-id" type="number" min="1" />
      </label>
      <button class="btn" data-testid="query" type="button" @click="reload">查询发运单</button>
    </div>

    <p v-if="message" :class="['page-foot', ok ? '' : 'error-text']">{{ message }}</p>

    <h3>授权清单（出库资格）</h3>
    <table class="data-table" data-testid="grant-table">
      <thead>
        <tr>
          <th>资格编号</th><th>代提人</th><th>角色</th><th>提货范围</th>
          <th>有效时段</th><th>状态</th><th>交接回执</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="grant in view?.授权清单 ?? []" :key="grant.id" :data-status="grant.status">
          <td>{{ grant.资格编号 }}</td>
          <td>{{ grant.代提人 }}</td>
          <td>{{ grant.角色 }}</td>
          <td>{{ formatScope(grant.提货范围) }}</td>
          <td>{{ grant.有效开始 }} ~ {{ grant.有效结束 }}</td>
          <td>{{ grant.status }}</td>
          <td>{{ grant.交接回执 ?? '—' }}</td>
          <td class="row-actions">
            <button
              v-if="grant.status === '有效'"
              class="link"
              type="button"
              :data-testid="`revoke-${grant.id}`"
              @click="onRevoke(grant.id)"
            >
              主管更正收回
            </button>
            <span v-else class="stat-label">不可撤回</span>
          </td>
        </tr>
        <tr v-if="!(view?.授权清单 ?? []).length">
          <td colspan="8" class="empty-state">暂无出库资格</td>
        </tr>
      </tbody>
    </table>

    <h3>交接窗口</h3>
    <div class="filter-bar">
      <label class="filter-item">
        <span>提货人（本人核验）</span>
        <input v-model="pickerName" data-testid="picker-name" placeholder="原车司机或代提人姓名" />
      </label>
      <button class="btn" type="button" data-testid="verify" @click="onVerify">本人核验</button>
      <label class="filter-item">
        <span>扫码明细（仓位:箱数，如 A:10）</span>
        <input v-model="scannedText" data-testid="scanned" placeholder="A:10" />
      </label>
      <button class="btn primary" type="button" data-testid="handover" @click="onHandover">
        扫码交接
      </button>
    </div>

    <h3>交接记录（库存扣减台账）</h3>
    <table class="data-table" data-testid="handover-table">
      <thead>
        <tr>
          <th>交接回执</th><th>提货人</th><th>身份</th><th>资格编号</th>
          <th>实际交接</th><th>件数</th><th>时间</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in view?.交接记录 ?? []" :key="row.id">
          <td>{{ row.交接回执 }}</td>
          <td>{{ row.提货人 }}</td>
          <td>{{ row.身份 }}</td>
          <td>{{ row.资格编号 ?? '原车直发' }}</td>
          <td>{{ formatScope(row.实际交接) }}</td>
          <td>{{ row.交接件数 }}</td>
          <td>{{ row.交接时间 }}</td>
        </tr>
        <tr v-if="!(view?.交接记录 ?? []).length">
          <td colspan="7" class="empty-state">尚未发生交接，未扣减库存</td>
        </tr>
      </tbody>
    </table>

    <div v-if="showGrant" class="modal-backdrop" data-testid="grant-modal">
      <form class="modal" @submit.prevent="submitGrant">
        <h3>登记一次性出库资格</h3>
        <label class="create-field">
          <span>发运单 ID</span>
          <input v-model.number="grantForm.shipment_id" type="number" required />
        </label>
        <label class="create-field">
          <span>代提人</span>
          <input v-model="grantForm.proxy_name" data-testid="grant-proxy" required />
        </label>
        <label class="create-field">
          <span>提货范围（仓位:箱数，逗号分隔，如 A:10）</span>
          <input v-model="grantForm.scopeText" data-testid="grant-scope" required />
        </label>
        <label class="create-field">
          <span>有效开始（YYYY-MM-DD HH:MM）</span>
          <input v-model="grantForm.valid_from" data-testid="grant-from" required />
        </label>
        <label class="create-field">
          <span>有效结束（YYYY-MM-DD HH:MM）</span>
          <input v-model="grantForm.valid_to" data-testid="grant-to" required />
        </label>
        <label class="create-field">
          <span>登记人</span>
          <input v-model="grantForm.registrar" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showGrant = false">取消</button>
          <button class="btn primary" data-testid="submit-grant" type="submit">确认登记</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  createGrant,
  getShipmentView,
  handover,
  revokeGrant,
  verifyPicker,
  type ShipmentPickupView,
} from '@/api/pickup-service'

const shipmentId = ref(3)
const view = ref<ShipmentPickupView | null>(null)
const message = ref('')
const ok = ref(true)
const pickerName = ref('')
const scannedText = ref('A:10')
const showGrant = ref(false)

const grantForm = ref({
  shipment_id: 3,
  proxy_name: '',
  scopeText: 'A:10',
  valid_from: '',
  valid_to: '',
  registrar: '调度员-周敏',
})

function formatScope(scope?: Record<string, number> | null): string {
  if (!scope || !Object.keys(scope).length) return '—'
  return Object.entries(scope).map(([key, value]) => `${key}:${value}`).join('，')
}

function parseScope(text: string): Record<string, number> {
  const result: Record<string, number> = {}
  for (const part of text.split(',').map((item) => item.trim()).filter(Boolean)) {
    const [position, qty] = part.split(':').map((item) => item.trim())
    const value = Number(qty)
    if (!position || !Number.isInteger(value) || value <= 0) {
      throw new Error(`提货范围片段「${part}」格式无效，应为 仓位:箱数`)
    }
    result[position] = value
  }
  return result
}

function notify(text: string, success = true) {
  message.value = text
  ok.value = success
}

async function reload() {
  try {
    view.value = await getShipmentView(shipmentId.value)
  } catch (error) {
    view.value = null
    notify(error instanceof Error ? error.message : '加载失败', false)
  }
}

function openGrant() {
  grantForm.value.shipment_id = shipmentId.value
  showGrant.value = true
}

async function submitGrant() {
  try {
    const scope = parseScope(grantForm.value.scopeText)
    const result = await createGrant({
      shipment_id: grantForm.value.shipment_id,
      proxy_name: grantForm.value.proxy_name,
      scope,
      valid_from: grantForm.value.valid_from,
      valid_to: grantForm.value.valid_to,
      registrar: grantForm.value.registrar || undefined,
    })
    showGrant.value = false
    notify(result.message, true)
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '登记失败', false)
  }
}

async function onRevoke(grantId: number) {
  try {
    const result = await revokeGrant({ grant_id: grantId, supervisor: '仓储主管' })
    notify(result.message, true)
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '撤回失败', false)
  }
}

async function onVerify() {
  try {
    const result = await verifyPicker(shipmentId.value, pickerName.value)
    if (result.ok) {
      notify(`核验通过：${result.身份}，可提范围 ${formatScope(result.可提范围)}`, true)
    } else {
      notify(`核验未通过：${result.reason}`, false)
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '核验失败', false)
  }
}

async function onHandover() {
  try {
    const scanned = parseScope(scannedText.value)
    const result = await handover({
      shipment_id: shipmentId.value,
      picker_name: pickerName.value,
      scanned,
    })
    notify(result.message, true)
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '交接失败', false)
  }
}

onMounted(reload)
</script>
