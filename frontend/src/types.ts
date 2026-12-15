export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  time?: string;
  emergencyNotice?: string;
  medicines?: PublicMedicineSummary[];
  followUps?: string[];
  // Phase 4.53 additive Gemini indicators (absent on deterministic replies).
  generalEducational?: boolean;
  evidenceUnavailable?: boolean;
  citations?: ChatCitation[];
}

export interface ChatCitation {
  id: string;
  medicine_id?: string | null;
  generic_name?: string | null;
  claim_type?: string | null;
  jurisdiction?: string | null;
  source_title?: string | null;
  source_url?: string | null;
}

export interface ChatResponse {
  session_id: string;
  reply: string;
  intent: string;
  entities: Record<string, unknown>;
  safety_flags: string[];
  disclaimer: string;
  emergency_notice: string | null;
  is_placeholder: boolean;
  // Phase 4.53 additive fields; optional for backward compatibility.
  provider?: string | null;
  citations?: ChatCitation[];
  is_general_educational?: boolean;
  evidence_unavailable?: boolean;
  correlation_id?: string | null;
}

export interface HealthResponse {
  status: string;
  version: string;
  database: {
    configured: boolean;
    status: string;
    detail?: string | null;
  };
  auth_configured: boolean;
}

export interface PublicIngredient {
  name: string;
  strength_text: string | null;
}

export interface PublicSourceAttribution {
  source_id: string | null;
  title: string | null;
  publisher: string | null;
  reference_identifier: string | null;
}

export interface PublicClaim {
  claim_type: string;
  claim_text: string;
  source_reference: string | null;
}

export interface PublicMedicineSummary {
  id: string;
  generic_name: string;
  strength_text: string | null;
  dosage_form: string | null;
  route_of_admin: string | null;
  jurisdiction: string;
  regulatory_status: string;
  manufacturer: string | null;
  brands: string[];
  ingredients: PublicIngredient[];
  source: PublicSourceAttribution | null;
  published_claims_count: number;
  clinical_status: "available" | "unavailable";
}

export interface PublicMedicineDetail extends PublicMedicineSummary {
  claims: PublicClaim[];
}

export interface PublicMedicineList {
  total: number;
  limit: number;
  offset: number;
  items: PublicMedicineSummary[];
}
