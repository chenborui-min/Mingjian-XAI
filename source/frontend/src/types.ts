export type Role = "admin" | "analyst" | "auditor";
export interface User {
  id: string;
  username: string;
  role: Role;
}
export interface Field {
  key: string;
  label: string;
  type: "number" | "category";
  in_model: boolean;
  locked: boolean;
  actionable: boolean;
  unit: string;
  meaning: string;
  values?: Array<string | number>;
  min?: number;
  max?: number;
  median?: number;
  integer?: boolean;
}
export interface Dataset {
  id: string;
  key: string;
  name: string;
  task: string;
  checksum: string;
  rows: number;
  positive: number;
  positive_rate: number;
  positive_label: string;
  negative_label: string;
  period: string;
  license: string;
  citation: string;
  source: string;
  fields: Field[];
  features: string[];
  audit: Record<string, unknown>;
  partitions: Record<string, { count: number; positive: number }>;
  test_unsealed: boolean;
  created_at: string;
}
export interface Scores {
  n: number;
  average_precision: number;
  roc_auc: number;
  f1: number;
  precision: number;
  recall: number;
  brier: number;
  log_loss: number;
  threshold: number;
  positive_rate: number;
  confusion_matrix: number[][];
  pr_curve: { recall: number[]; precision: number[] };
  roc_curve: { fpr: number[]; tpr: number[] };
  calibration: Array<{
    prediction: number | null;
    observed: number | null;
    count: number;
  }>;
}
export interface Model {
  id: string;
  dataset_id: string;
  family: string;
  name: string;
  state: string;
  active: boolean;
  checksum: string;
  created_at: string;
  manifest: {
    metrics: Scores;
    base_metrics: Scores;
    threshold: number;
    evaluation_note: string;
    evaluation_split: string;
    profile: string;
    seed: number;
    training_seconds: number;
    size_bytes: number;
    feature_names: string[];
    global_importance: Array<{ key: string; label: string; value: number }>;
    capabilities: Record<string, boolean>;
    config: Record<string, unknown>;
    validation?: Record<string, unknown>;
    mlflow_run_id?: string;
    tracking_error?: string;
  };
}
export interface Case {
  id: string;
  dataset_id: string;
  title: string;
  state: string;
  revision: number;
  input: Record<string, string | number>;
  input_hash: string;
  created_at: string;
  source_row: number | null;
  review_priority?: {
    policy_id: string;
    score: number;
    cutoff: number;
    review_required: boolean;
  } | null;
}
export interface Snapshot {
  input: Record<string, string | number>;
  input_hash: string;
  model_id: string;
  model_name: string;
  model_family: string;
  model_checksum: string;
  probability: number;
  base_probability: number;
  threshold: number;
  predicted_class: number;
  positive_label: string;
  negative_label: string;
  review_reasons: string[];
  diagnostic_status: string;
  seconds: number;
  pipeline: Array<{ stage: string; value: unknown }>;
}
export interface Prediction {
  id: string;
  model_id: string;
  case_id: string;
  created_at: string;
  snapshot: Snapshot;
  snapshot_hash: string;
}
export interface Contribution {
  key: string;
  label?: string;
  value?: string | number;
  contribution: number;
}
export interface Explanation {
  model_id: string;
  probability_shap: {
    base_value: number;
    target_value: number;
    additivity_residual: number;
    contributions: Contribution[];
    output_space: string;
    permutations: number;
    background_size: number;
  };
  lime: {
    conditions: Array<{ condition: string; coefficient: number }>;
    independent_weighted_mae: number;
    independent_weighted_r2: number | null;
    fit_score: number;
    comparison_note: string;
  };
  native: {
    kind: string;
    nodes?: Array<{
      node: number;
      leaf: boolean;
      feature?: string;
      observed?: number;
      threshold?: number;
      branch?: string;
      samples: number;
    }>;
    features?: string[];
    steps?: Array<{ step: number; weights: number[] }>;
    contributions?: Contribution[];
    base_value?: number;
    target_value?: number;
    output_space?: string;
    note?: string;
  };
  tree_shap?: {
    base_value: number;
    contributions: Contribution[];
    output_space: string;
  };
  diagnostics: {
    shap_top_k_jaccard: number[];
    shap_contribution_std: number[];
    lime_independent_mae_mean: number;
    reference_distance: number;
    outside_observed_range: string[];
    reason_codes: string[];
    status: string;
    repeats: number;
  };
  seconds: number;
}
export interface Candidate {
  probability: number;
  values: Record<string, string | number>;
  distance: number;
  changed: number;
  changes: Array<{
    key: string;
    label: string;
    before: string | number;
    after: string | number;
  }>;
  hard_constraints_pass: boolean;
  input_stress_validity: number;
  screening_input_validity?: number;
  support_distance: number;
  model_audit: Array<{ model_id: string; probability: number }>;
  model_update_validity?: number | null;
}
export interface Counterfactual {
  mode: "historical" | "action";
  status: string;
  candidates: Candidate[];
  message: string;
  original_probability?: number;
  threshold?: number;
  target_boundary?: number;
  toward_low?: boolean;
  generation_calls: number;
  audit_calls: number;
  seconds: number;
  model_update_audit?: string;
}
export interface Evidence<T = Explanation | Counterfactual> {
  id: string;
  prediction_id: string;
  job_id: string;
  kind: string;
  checksum: string;
  result: T;
  created_at: string;
}
export interface Review {
  id: string;
  prediction_id: string;
  decision: string;
  comment: string;
  created_at: string;
}
export interface CaseDetail extends Case {
  predictions: Prediction[];
  evidence: Evidence[];
  reviews: Review[];
}
export interface Job {
  id: string;
  kind: string;
  state: string;
  stage: string;
  progress: number;
  cancel_requested: boolean;
  created_at: string;
  finished_at: string | null;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: { message: string; code: string } | null;
}
export interface Experiment {
  id: string;
  dataset_id: string;
  kind: string;
  status: string;
  path: string;
  created_at: string;
  summary: Record<string, unknown>;
}
export interface Overview {
  cases: number;
  pending_review: number;
  models: number;
  evidence: number | null;
  datasets: Dataset[];
  jobs: Job[];
  releases: Array<{ id: string; model_id: string; created_at: string }>;
}
