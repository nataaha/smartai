/** Mirrors `smartai/server/site/schemas.py`. All plain text: render it as text, never as HTML. */
export type LandingPage = "landing" | "login";

export interface SiteSettings {
  landing_page: LandingPage;
  platform_name: string;
  tagline: string;
  hero_title: string;
  hero_highlight: string;
  hero_text: string;
  login_headline: string;
  login_message: string;
  login_notice: string;
}

export interface SiteMe {
  can_edit: boolean;
  updated_by: string | null;
  updated_at: string | null;
}
