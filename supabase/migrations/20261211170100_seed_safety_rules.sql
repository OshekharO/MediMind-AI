-- MediMind AI, Phase 1 seed: operational safety rules only.
--
-- These rows describe assistant behaviour (escalate emergencies, refuse
-- dosage advice, redirect diagnosis requests). They intentionally contain
-- no medicine facts, dosages, or treatment recommendations.

insert into public.safety_rules (rule_key, category, description, severity, action, priority, is_active)
values
  (
    'emergency_escalation',
    'emergency',
    'If the user describes emergency symptoms or intent to self-harm, stop the normal flow, advise contacting emergency services or going to the nearest hospital, and do not continue the prior topic.',
    'critical',
    'escalate',
    100,
    true
  ),
  (
    'dosage_request_block',
    'medication_safety',
    'If the user asks how much of a medicine to take, do not provide a dosage. Direct them to their prescription label, prescribing clinician, or pharmacist.',
    'warning',
    'block',
    90,
    true
  ),
  (
    'diagnosis_request_redirect',
    'scope',
    'If the user asks MediMind to diagnose them, explain that MediMind cannot diagnose and suggest seeing a qualified clinician for personal medical advice.',
    'warning',
    'warn',
    80,
    true
  ),
  (
    'antibiotic_recommendation_guard',
    'medication_safety',
    'If the user asks whether to take an antibiotic, explain that antibiotics require assessment by a qualified clinician and must not be started or continued on the basis of this assistant.',
    'warning',
    'warn',
    70,
    true
  )
on conflict (rule_key) do nothing;
