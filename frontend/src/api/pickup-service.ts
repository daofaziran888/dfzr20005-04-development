/** 代提核准专用接口：一次性出库资格的签发、收回、本人核验与扫码交接。 */
import { request } from './client'

export type GrantRow = {
  id: number
  status: string
  资格编号: string
  发运单: number
  代提人: string
  角色: string
  提货范围: Record<string, number>
  有效开始: string
  有效结束: string
  登记人: string
  登记时间: string
  撤回时间: string | null
  交接回执: string | null
}

export type HandoverRow = {
  id: number
  交接回执: string
  发运单: number
  提货人: string
  身份: string
  资格编号: string | null
  实际交接: Record<string, number>
  交接件数: number
  交接时间: string
}

export type ShipmentPickupView = {
  发运单: number
  登记编号: string
  原车司机: string
  发运仓位: Record<string, number>
  已交接明细: Record<string, number>
  已交接箱数: number
  交接状态: string
  剩余可交: Record<string, number>
  授权清单: GrantRow[]
  交接记录: HandoverRow[]
  仓储现场库存: Record<string, number>
}

export type ActionResponse = {
  ok: boolean
  message: string
  entry?: Record<string, unknown> | null
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const data = await response.json()
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : '操作未成功')
  }
  return data as T
}

export function createGrant(input: {
  shipment_id: number
  proxy_name: string
  scope: Record<string, number>
  valid_from: string
  valid_to: string
  registrar?: string
}): Promise<ActionResponse> {
  return post('/api/pickup/grants', input)
}

export function revokeGrant(input: {
  grant_id?: number
  grant_no?: string
  reason?: string
  supervisor?: string
}): Promise<ActionResponse> {
  return post('/api/pickup/revocations', input)
}

export function verifyPicker(shipment_id: number, picker_name: string): Promise<{
  ok: boolean
  reason?: string
  身份?: string
  资格编号?: string | null
  可提范围?: Record<string, number>
}> {
  return post('/api/pickup/verify', { shipment_id, picker_name })
}

export function handover(input: {
  shipment_id: number
  picker_name: string
  scanned: Record<string, number>
}): Promise<ActionResponse> {
  return post('/api/pickup/handovers', input)
}

export async function getShipmentView(shipment_id: number): Promise<ShipmentPickupView> {
  const response = await request(`/api/pickup/shipments/${shipment_id}`)
  if (!response.ok) throw new Error('发运单交接视图读取失败')
  return (await response.json()) as ShipmentPickupView
}
