/** Bodies of the FastAPI `/bi` routes (Superset dashboards). */

export interface BiCapabilities {
  /** Has at least one dashboard to look at. */
  view: boolean;
  /** BI setup: syncs the dashboards and opens Superset as an editor. */
  design: boolean;
  /** Renames, reorders, hides and removes dashboards. */
  manage: boolean;
  /** May open Superset itself (single sign-on). */
  superset: boolean;
}

export interface BiMe {
  organization?: string | null;
  /** False when the server has no `superset:` section. */
  configured: boolean;
  capabilities: BiCapabilities;
}

export interface Dashboard {
  id: string;
  slug: string;
  title: string;
  organization?: string | null;
  position: number;
  active: boolean;
  embeddable: boolean;
  can_edit: boolean;
  superset_id?: number | null;
  updated_at?: string | null;
}

export interface DashboardUpdate {
  title?: string;
  position?: number;
  active?: boolean;
}

export interface SyncResult {
  added: number;
  updated: number;
  deactivated: number;
  dashboards: Dashboard[];
}

/** What the embedding SDK needs; the Superset address is only ever learnt from here. */
export interface EmbedInfo {
  dashboard_id: string;
  embedded_id: string;
  superset_domain: string;
  guest_token: string;
}

export interface SsoStart {
  /** A path inside Superset. */
  next?: string;
  /** Or a dashboard to open (its slug). */
  dashboard?: string;
}

export interface SsoUrl {
  url: string;
  expires_in: number;
}
