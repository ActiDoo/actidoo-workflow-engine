// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

export interface LoginState {
  username?: string;
  is_logged_in?: boolean;
  can_access_wf?: boolean;
  can_access_wf_admin?: boolean;
}

export interface LoginUrl {
  login_url: string;
}

export interface UserTask {
  name: string;
  title: string;
  id: string;
  jsonschema: object;
  uischema: object;
  lane: string;
  assigned_user?: {
    id: string;
    full_name: string;
    username?: string;
    email?: string;
  };
  assigned_delegate_user?: { id: string; full_name: string } | null;
  assigned_to_me?: boolean;
  assigned_to_me_as_delegate?: boolean;
  can_be_assigned_as_delegate?: boolean;
  can_be_unassigned?: boolean;
  can_cancel_workflow?: boolean;
  can_delete_workflow?: boolean;
  state_completed?: boolean;
  data?: object;
  completed_by_user?: { id: string; full_name: string } | null;
  completed_by_delegate_user?: { id: string; full_name: string } | null;
  delegate_submit_comment?: string | null;
  is_readonly?: boolean;
  /** When the task was submitted; only set once it is completed. */
  completed_at?: string | null;
}

export interface WorkflowInstanceMeta {
  id: string;
  title: string;
  subtitle?: string | null;
  is_completed: boolean;
  is_readonly?: boolean;
}

export interface GetUserTasksResponse {
  usertasks: UserTask[];
  /** The instance the tasks belong to — null when the user may not see it. */
  workflow_instance?: WorkflowInstanceMeta | null;
}

export interface SubmitTaskDataErrorResponse {
  error_schema: object;
}

export type StartWorkflowRequest =
  | { name: string; data?: Record<string, unknown> }
  | { copy_from: string };

export interface StartWorkflowResponse {
  workflow_instance_id: string;
}

export interface StartWorkflowPreviewResponse {
  name: string;
  title: string;
  subtitle?: string;
  task: UserTask | null;
}

export type FormTemplateMode = 'off' | 'blacklist' | 'whitelist';

// Mirrors ROW_ID_KEY / UI_FIELD_LAYOUT in backend wf/constants.py (ADR 010).
// ROW_ID_KEY: technical row identity of dynamic-list items - lives in form
// DATA only, never in a schema. UI_FIELD_LAYOUT: items rendered with it are
// the signature by which dynamic lists are recognized.
export const ROW_ID_KEY = '_row_id';
export const UI_FIELD_LAYOUT = 'layout';

// Mirrors BFF_CONTRACT_VERSION / BFF_CLIENT_VERSION_HEADER in backend
// wf/constants.py (ADR 011). Every BFF request carries this number; the backend
// serves only an exact match and refuses everything else, so a tab that survived
// a deploy cannot keep submitting against a contract it no longer speaks.
//
// Bump BOTH constants IN THE SAME COMMIT as the breaking change. Deliberately a
// source constant and not a VITE_* variable: it has to be baked into the bundle
// and reviewed together with the change that makes it necessary.
export const BFF_CONTRACT_VERSION = 3;
export const BFF_CLIENT_VERSION_HEADER = 'X-WFE-Client-Version';

export interface FormTemplateSummary {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface FormTemplateListResponse {
  templates: FormTemplateSummary[];
  template_mode: FormTemplateMode;
}

export interface SkippedTemplateField {
  key: string;
  label: string;
  value?: unknown;
}

export interface ResolveTemplateResponse {
  applicable_data: Record<string, unknown>;
  skipped_fields: SkippedTemplateField[];
}

export interface GetWorkflowResponse {
  workflows: Array<{
    name: string;
    title: string;
  }>;
}

export interface PinnedWorkflowsResponse {
  pinned_workflow_names: string[];
}

export type WorkflowDeadlineLevel = 'normal' | 'urgency' | 'critical';

export interface WorkflowDeadline {
  urgency_at?: string | null;
  critical_at?: string | null;
  level?: WorkflowDeadlineLevel;
}

export interface TaskItemResponse {
  task: TaskItem;
}

export interface WorkflowInstance {
  id: string;
  name?: string;
  title?: string;
  subtitle?: string;
  is_completed?: boolean;
  created_at?: string;
  priority_date?: string | null;
  active_tasks?: ActiveTaskInstance[];
  completed_tasks?: ActiveTaskInstance[];
  is_readonly?: boolean;
  deadline?: WorkflowDeadline | null;
}
export interface AdminGraphInstance {
  id: string;
  name?: string;
  title?: string;
  created_at?: string;
}

export interface AdminWorkflowInstance {
  id: string;
  name?: string;
  title?: string;
  subtitle?: string;
  created_at?: string;
  completed_at?: string | null;
  is_completed?: boolean;
  has_task_in_error_state?: boolean;
  created_by?: User;
  cancelled_by?: User | null;
  cancel_reason?: string | null;
  is_readonly?: boolean;
}

export interface MyInitiatedWorkflowInstance {
  id: string;
  name: string;
  title?: string;
  subtitle?: string;
  active_tasks?: ActiveTaskInstance[];
  created_at?: Date;
  completed_at?: Date;
  cancelled_by?: User | null;
  cancel_reason?: string | null;
  is_readonly?: boolean;
  deadline?: WorkflowDeadline | null;
}

export interface ActiveTaskInstance {
  id: string;
  name?: string;
  title?: string;
  assigned_user?: User;
  assigned_delegate_user?: User | null;
  completed_by_user?: User | null;
  completed_by_delegate_user?: User | null;
  delegate_submit_comment?: string | null;
  can_be_assigned_as_delegate?: boolean;
  created_at?: string | Date;
  is_readonly?: boolean;
  deadline?: WorkflowDeadline | null;
}

export interface TaskItem {
  id: string;
  name?: string;
  title?: string;
  lane?: string;
  lane_roles?: string[];
  lane_initiator?: boolean;
  jsonschema?: object;
  uischema?: object;
  assigned_user?: User;
  assigned_delegate_user?: User | null;
  completed_by_user?: User | null;
  completed_by_delegate_user?: User | null;
  delegate_submit_comment?: string | null;
  triggered_by?: User;
  data?: object;
  state_ready?: boolean;
  state_completed?: boolean;
  state_error?: boolean;
  state_cancelled?: boolean;
  created_at?: Date;
  completed_at?: Date;
  workflow_instance?: WorkflowInstance;
  error_stacktrace?: string;
  is_readonly?: boolean;
  deadline?: WorkflowDeadline | null;
}

export interface User {
  id: string;
  full_name: string;
  email: string;
  workflows_the_user_is_admin_for: string[];
}

export interface AdminUser {
  id: string;
  username?: string | null;
  email?: string | null;
  first_name?: string | null;
  last_name?: string | null;
  full_name?: string | null;
  is_service_user?: boolean | null;
  created_at?: string | null;
  roles?: string[];
}

export interface UserDelegation {
  delegate_user_id: string;
  valid_until?: string | null;
  delegate?: {
    id: string;
    full_name: string;
    email?: string;
  };
}

export interface AdminUserDelegation {
  delegate?: {
    id: string;
    full_name?: string | null;
    email?: string | null;
    username?: string | null;
  } | null;
  valid_until?: string | null;
}

export interface GetUserDetailResponse {
  user?: AdminUser;
  delegations?: AdminUserDelegation[];
}

export interface LocaleItem {
  /** IETF BCP-47 locale code, e.g. "en", "de-DE", "fr-CH" */
  key: string;
  /** Human-readable label, e.g. "English", "German (Germany)" */
  label: string;
}

export interface UserSettings {
  locale: string;
  supported_locales: LocaleItem[];
  delegations: UserDelegation[];
  receive_error_task_reminder: boolean;
}

export interface PcValueLabelItem {
  value: string;
  label: string;
}

export type ComboBoxOptions = Record<string, PcValueLabelItem[]>;

export interface ReplaceTaskDataRequestData {
  task_id: string;
  data: string;
}

export interface ExecuteErroneousTaskRequestData {
  task_id: string;
}

export enum WorkflowState {
  READY = 'ready',
  COMPLETED = 'completed',
}

export interface SearchWfUsersResponse {
  options: SearchWfUserItem[];
}

export interface SearchWfUserItem {
  value: string;
  label: string;
}

export interface RefreshGetWorkflowSpec {
  id: string;
  created_at: string;
  files: RefreshGetWorkflowSpecItem[];
  name: string;
  version: number;
}

export interface RefreshGetWorkflowSpecItem {
  id: string;
  created_at: string;
  file_name: string;
  file_type: string;
  file_hash: string;
  file_content: string;
  file_bpmn_process_id: string;
}

export interface GetWorkflowStatisticsResponse {
  workflows: Array<{
    name: string;
    title: string;
    active_instances: number;
    completed_instances: number;
    estimated_saved_mins_per_instance: number;
    estimated_instances_per_year: number;
    estimated_savings_per_year: number;
  }>;
}

export interface GetSystemInformationResponse {
  build_number: string;
}

// Number ranges (ADR 012): read-only administrative view
export interface NumberRangeScopeStatus {
  scope_key: string;
  count: number;
  highest_value: number;
  last_formatted: string;
  last_issued_at: string | null;
}

export interface NumberRangeSummary {
  name: string;
  table: string;
  workflows: string[];
  scopes: NumberRangeScopeStatus[];
}

export interface GetNumberRangesResponse {
  ranges: NumberRangeSummary[];
}

export interface NumberRangeAllocation {
  scope_key: string;
  value: number;
  formatted: string;
  workflow_instance_id: string;
  workflow_instance_task_id: string;
  alloc_key: string;
  created_at: string | null;
}

// A projection as an administrator sees it (Admin → Projections).
export interface ProjectionStatus {
  name: string;
  workflow: string;
  revision: number | null;
  status: 'rebuilding' | 'updating' | 'up_to_date';
  rebuild_started_at: string | null;
  rebuild_finished_at: string | null;
  // How many workflow instances the rebuild has asked for, and how many there are.
  rebuilt: number;
  instances: number;
  pending: number;
  oldest_pending_since: string | null;
  failed: number;
  last_success_at: string | null;
}

export interface GetProjectionsResponse {
  projections: ProjectionStatus[];
}

// A workflow instance for which a projection gave up.
export interface ProjectionFailure {
  workflow_instance_id: string;
  attempts: number;
  last_attempt_at: string | null;
  error: string | null;
  pending_since: string | null;
  requested_revision: number;
  processed_revision: number | null;
  processed_at: string | null;
}

// One finished attempt to project a workflow instance.
export interface ProjectionRun {
  id: number;
  workflow_instance_id: string;
  outcome: 'published' | 'failed';
  workflow_revision: number;
  projection_revision: number;
  finished_at: string;
  duration_ms: number;
  row_count: number | null;
  detail: string | null;
}

export interface TaskState {
  title: string;
  ready_counter: number;
  error_counter: number;
}

export interface GetTaskStatesPerWorkflowResponse {
  workflow_name: string;
  tasks: Record<string, TaskState>;
}

interface Bounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface BusinessObject {
  id: string;
  $type: string;
}

export interface BpmnElement {
  id: string;
  children: BpmnElement[];
  labels: string[];
  businessObject: BusinessObject;
  di: {
    id: string;
    bounds: Bounds;
  };
  x: number;
  y: number;
  width: number;
  height: number;
}
