import type { InventorySession } from './client';

/** Sessions have no name: "Warehouse · 2026-12-01 – 2026-12-31". */
export function sessionTitle(session: InventorySession): string {
  const where = session.location?.name ?? 'No location';
  return `${where} · ${session.date_from} – ${session.date_to}`;
}
