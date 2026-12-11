export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** Local time the message was shown, e.g. "4:32 pm". */
  time?: string;
  emergencyNotice?: string;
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
