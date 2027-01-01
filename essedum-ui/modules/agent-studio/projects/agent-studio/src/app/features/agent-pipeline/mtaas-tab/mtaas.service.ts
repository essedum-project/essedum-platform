import { HttpClient } from '@angular/common/http';
import { Inject, Injectable } from '@angular/core';
import {
  AbstractControl,
  FormControl,
  FormGroup,
  ValidationErrors,
  ValidatorFn,
  Validators,
} from '@angular/forms';
import { Observable, of, throwError } from 'rxjs';
import { catchError, delay, map, switchMap } from 'rxjs/operators';
import { Services } from '@essedum/shared-lib';
import { DatasetServices } from '../../dataset/dataset-service';

// ---------------------------------------------------------------------------
// Models
// ---------------------------------------------------------------------------

export type MtaasRunState =
  | 'QUEUED'
  | 'ADMITTED'
  | 'RUNNING'
  | 'EVALUATING'
  | 'RETRYING'
  | 'NEEDS_REVIEW'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'CANCELLED'
  /** Display-only fallback for unrecognised states. The backend has no PENDING state, so it is never queried. */
  | 'PENDING';

export type MtaasWizardStepKey = 'template' | 'dataset' | 'parameters' | 'resources' | 'review';

export interface MtaasResources {
  gpus: number;
  gpuType?: string;
  cpu: string;
  memory: string;
}

/** Raw run row: resources may arrive nested as {gpus,gpuType,cpu,memory}. */
export interface MtaasRunDto extends Partial<MtaasRun> {
  resources?: MtaasResources | null;
}

export interface MtaasRun {
  runId: string;
  displayName?: string;
  projectId?: number;
  templateId?: number;
  templateName: string;
  templateVersion: number;
  datasetId: string;
  datasetVersion: string;
  gpus: number;
  gpuType?: string;
  cpu: string;
  memory: string;
  state: MtaasRunState;
  queuePosition?: number;
  createdAt: string;
  computeTargetId?: number | null;
}

export interface MtaasRunAttempt {
  attempt: number;
  state: MtaasRunState;
  startedAt: string;
  finishedAt?: string;
  message?: string;
}

export interface MtaasRunDetail extends MtaasRun {
  pipeline?: MtaasPipelineExecution | null;
  projectId: number;
  computeTargetId?: number;
  computeTargetName: string;
  /** Connection the run was submitted with; null for runs submitted before connections were added. */
  connectionId?: number | null;
  connectionName?: string | null;
  priority: number;
  params: Record<string, unknown>;
  attempts: MtaasRunAttempt[];
}

export interface MtaasPage<T> {
  content: T[];
  totalElements: number;
  totalPages: number;
  number: number;
  size: number;
}

export interface MtaasRunQuery {
  projectId?: number;
  state: MtaasRunState | '';
  templateId: number | null;
  /** Only runs on this compute target (runtime). Omitted or null means all targets. */
  targetId?: number | null;
  /** Only runs started by this pipeline. Omitted means all runs. */
  pipelineName?: string;
  page: number;
  size: number;
}

export interface MtaasJsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  enum?: unknown[];
  enumNames?: string[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  examples?: unknown[];
}

export interface MtaasJsonSchema {
  type?: string;
  properties?: Record<string, MtaasJsonSchemaProperty>;
  required?: string[];
}

export interface MtaasTemplate {
  id: number;
  name: string;
  version: number;
  framework: string;
  description: string;
  enabled: boolean;
  defaultCpu: string;
  defaultMemory: string;
  defaultGpus: number;
  defaultGpuType?: string;
  tags?: string[];
  paramSchema?: MtaasJsonSchema;
}

/** Raw training_template row: resources arrive as default_resources JSON. */
export interface MtaasTemplateDto extends Partial<MtaasTemplate> {
  id: number;
  name: string;
  defaultResources?: { gpus?: number; gpuType?: string; cpu?: string; memory?: string } | null;
  param_schema?: MtaasJsonSchema;
}

export interface MtaasDataset {
  id: string;
  name: string;
  versions: string[];
  /** Location in training storage (s3://bucket/projectId/...), or null when there is none yet. */
  uri?: string | null;
  /** The dataset is a file in S3/MinIO storage; the server copies it into training storage when the run is submitted. */
  stageable?: boolean;
}

/** Template parameter the trainer reads the dataset from; the wizard fills it from the selected dataset. */
export const MTAAS_DATA_URI_PARAM = 'data_uri';

export interface MtaasPipelineExecution {
  name: string;
  entrypoint: string;
  mode: 'SCRIPT' | 'SDK';
  datasetUri?: string;
}

export interface MtaasPipelineOption {
  name: string;
  alias: string;
  files: string[];
  settings: Record<string, unknown>;
}

export function pipelineEntrypointValid(entrypoint: string, mode: string, files: readonly string[]): boolean {
  const [file, fn, ...extra] = entrypoint.split(':');
  if (!file.endsWith('.py') || file.startsWith('/') || /[\\\0]/.test(file)
      || file.split('/').some((part) => !part || part === '.' || part === '..') || !files.includes(file)) {
    return false;
  }
  return extra.length === 0 && (mode === 'SCRIPT' ? fn === undefined
    : mode === 'SDK' && /^[A-Za-z_][A-Za-z0-9_]*$/.test(fn ?? ''));
}

export function pipelineParamDefaults(settings: Record<string, unknown>): Record<string, unknown> {
  const params: Record<string, unknown> = {};
  const aliases: Record<string, string> = {
    epochs: 'epochs', batchSize: 'batch_size', lr: 'learning_rate',
    loraRank: 'lora_r', loraAlpha: 'lora_alpha', maxLen: 'max_length',
  };
  for (const [key, alias] of Object.entries(aliases)) {
    const raw = settings[key];
    if (raw !== undefined && raw !== null && raw !== '') {
      const value = typeof raw === 'string' && Number.isFinite(Number(raw)) ? Number(raw) : raw;
      params[key] = value;
      params[alias] = value;
    }
  }
  return params;
}

export interface MtaasComputeTarget {
  id: number;
  name: string;
  available: boolean;
  gpuTypes: string[];
}

/**
 * GET /training/connections: an organization connection and the compute target it selects. computeTargetId is null
 * when an admin has not linked the connection to a target. Connection details (URLs, tokens) are never returned.
 */
export interface MtaasConnection {
  id: number;
  name: string;
  alias: string;
  type: string;
  computeTargetId: number | null;
  computeTargetName: string | null;
}

/** Raw compute_target row from the ICIP API. */
export interface MtaasComputeTargetDto {
  id: number;
  name: string;
  type?: string;
  status?: 'HEALTHY' | 'DEGRADED' | 'UNREACHABLE';
  enabled?: boolean;
  config?: { gpuTypes?: string[] } | null;
  available?: boolean;
  gpuTypes?: string[];
}

/** gpu_quota row: bounded GPU share of one project on one compute target. */
export interface MtaasQuota {
  projectId: number;
  computeTargetId: number;
  maxConcurrentGpus: number;
  priorityCeiling: number;
  gpuHoursMonth?: number | null;
}

/** GET /training/targets/{id}/cluster-info: live view of the target's Kubernetes (AKS) cluster from the executor. */
export interface MtaasClusterInfo {
  server: {
    clusterName?: string | null;
    apiServer?: string | null;
    namespace?: string | null;
    version?: string | null;
    platform?: string | null;
  };
  nodeCount: number;
  readyNodes: number;
  totalCpu: number;
  totalMemoryGi: number;
  totalGpus: number;
  freeGpus: number;
  gpuTypes: string[];
  pools: MtaasClusterPool[];
  nodes: MtaasClusterNode[];
  fetchedAt?: string;
  /** Live usage and GPU VRAM. Optional: the backend omits a field until metrics or GPU discovery provide it. */
  usage?: MtaasClusterUsage | null;
}

export interface MtaasClusterUsage {
  cpuUsedCores?: number | null;
  memoryUsedGi?: number | null;
  gpuVramTotalGi?: number | null;
  gpuVramUsedGi?: number | null;
}

/** GET /training/targets/{id}/health: live connectivity probe of a runtime. reason is set only when ok is false. */
export interface MtaasTargetHealth {
  targetId: number;
  ok: boolean;
  checkedAt: string;
  reason?: string | null;
}

export interface MtaasClusterPool {
  pool: string;
  instanceType?: string | null;
  gpuTypes: string[];
  nodes: number;
  readyNodes: number;
  cpu: number;
  memoryGi: number;
  gpus: number;
  gpusUsed: number;
  gpusFree: number;
  /** Total GPU VRAM of the pool in GiB. Optional: omitted until the backend reports it per pool. */
  gpuVramGi?: number | null;
}

export interface MtaasClusterNode {
  name: string;
  pool: string;
  gpuType?: string | null;
  instanceType?: string | null;
  zone?: string | null;
  ready: boolean;
  schedulable: boolean;
  kubeletVersion?: string | null;
  osImage?: string | null;
  containerRuntime?: string | null;
  cpu: number;
  cpuRequested: number;
  memoryGi: number;
  memoryRequestedGi: number;
  gpus: number;
  gpusUsed: number;
  /** VRAM of the node's GPU in GiB. Optional: omitted until the backend reports it per node. */
  gpuVramGi?: number | null;
}

/** One row of GET /queue?targetId: queued and running runs on a target, in admission order. */
export interface MtaasQueueEntry {
  runId: string;
  /** null for other projects' rows (privacy: they still hold their place in the queue). */
  projectId: number | null;
  state: MtaasRunState;
  gpus: number;
  priority: number;
  queuePosition?: number | null;
  /** Runtime the run is on. */
  computeTargetId?: number | null;
}

export interface MtaasSubmitRequest {
  projectId: number;
  templateId: number;
  templateVersion: number;
  computeTargetId: number;
  /** Connection that selected computeTargetId; ICIP checks it is linked to that target. */
  connectionId?: number;
  /** UI-only label; not part of the ICIP contract yet, backend may ignore it. */
  displayName?: string;
  dataset: { id: string; version: string };
  /** Organization the dataset belongs to; ICIP looks the dataset up in it. Defaults to the session organization. */
  organization?: string;
  params: Record<string, unknown>;
  resources: MtaasResources;
  priority: number;
  /** Pipeline that started this run; lets the pipeline Monitor find it. */
  pipelineName?: string;
  pipeline?: MtaasPipelineExecution;
}

export interface MtaasSubmitResponse {
  runId: string;
  state: MtaasRunState;
  queuePosition: number | null;
  /** Priority actually used (clamped to the quota's priorityCeiling). */
  priority?: number;
}

export interface MtaasProblemDetails {
  type?: string;
  title: string;
  status: number;
  detail?: string;
  instance?: string;
  reason?: string;
  fieldErrors?: Record<string, string[]>;
}

export interface MtaasFieldErrorMap {
  [field: string]: string[];
}

export const MTAAS_RUN_STATES: MtaasRunState[] = [
  'QUEUED',
  'ADMITTED',
  'RUNNING',
  'EVALUATING',
  'RETRYING',
  'NEEDS_REVIEW',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
];
/** States the stop endpoint accepts (backend TrainingRunService.STOPPABLE). Finished runs have nothing to stop. */
export const MTAAS_STOPPABLE_STATES: MtaasRunState[] = ['QUEUED', 'ADMITTED', 'RUNNING', 'RETRYING'];

export function isStoppable(state: string | null | undefined): boolean {
  return (MTAAS_STOPPABLE_STATES as string[]).includes(state ?? '');
}

/** States the backend still moves forward by itself (queue -> admit -> run -> evaluate), so the UI keeps refreshing them. */
export const MTAAS_ACTIVE_STATES: MtaasRunState[] = ['QUEUED', 'ADMITTED', 'RUNNING', 'EVALUATING', 'RETRYING'];
export function isActiveRunState(state: string | null | undefined): boolean {
  return (MTAAS_ACTIVE_STATES as string[]).includes(state ?? '');
}

/** POST /runs/{id}/stop response (backend ActionResponse); only `state` is used by the UI. */
export interface MtaasActionResponse {
  operationId?: string;
  deploymentId?: string;
  state: MtaasRunState;
  attempt?: number;
  version?: number;
}

export const MTAAS_PRIORITY_MAX = 100;
export const MTAAS_PRIORITY_DEFAULT = 50;

// ---------------------------------------------------------------------------
// Helpers: DTO adapters, quota and queue arithmetic
// ---------------------------------------------------------------------------

export function normalizeTemplate(dto: MtaasTemplateDto): MtaasTemplate {
  const res = dto.defaultResources ?? {};
  return {
    id: dto.id,
    name: dto.name,
    version: dto.version ?? 1,
    framework: dto.framework ?? 'CUSTOM',
    description: dto.description ?? '',
    enabled: dto.enabled ?? true,
    defaultCpu: dto.defaultCpu ?? res.cpu ?? '',
    defaultMemory: dto.defaultMemory ?? res.memory ?? '',
    defaultGpus: dto.defaultGpus ?? res.gpus ?? 0,
    defaultGpuType: dto.defaultGpuType ?? res.gpuType,
    tags: dto.tags,
    paramSchema: dto.paramSchema ?? dto.param_schema,
  };
}

export function normalizeTarget(dto: MtaasComputeTargetDto): MtaasComputeTarget {
  return {
    id: dto.id,
    name: dto.name,
    available: dto.available ?? ((dto.enabled ?? true) && dto.status !== 'UNREACHABLE'),
    gpuTypes: dto.gpuTypes ?? dto.config?.gpuTypes ?? [],
  };
}

export function normalizeRun<T extends MtaasRunDto>(dto: T): T & MtaasRun {
  const res = dto.resources;
  return {
    ...dto,
    gpus: dto.gpus ?? res?.gpus ?? 0,
    gpuType: dto.gpuType ?? res?.gpuType,
    cpu: dto.cpu ?? res?.cpu ?? '',
    memory: dto.memory ?? res?.memory ?? '',
    state: normalizeRunState(dto.state),
    // Backend sends null when the run is not queued.
    queuePosition: dto.queuePosition ?? undefined,
  } as T & MtaasRun;
}

/** GPUs the project already holds on the target: ADMITTED + RUNNING, as the admission scheduler counts them. */
export function usedGpusFor(queue: MtaasQueueEntry[], projectId: number): number {
  return queue
    .filter((e) => e.projectId === projectId && (e.state === 'ADMITTED' || e.state === 'RUNNING'))
    .reduce((sum, e) => sum + (e.gpus || 0), 0);
}

export function queuedCount(queue: MtaasQueueEntry[]): number {
  return queue.filter((e) => e.state === 'QUEUED').length;
}

/** Priority is capped by the quota ceiling so a project cannot jump the queue with 100. */
export function effectivePriority(priority: number, ceiling: number | null | undefined): number {
  const cap = ceiling ?? MTAAS_PRIORITY_MAX;
  return Math.max(0, Math.min(Number(priority) || 0, cap, MTAAS_PRIORITY_MAX));
}

/**
 * Expected position of a new run: queue order is priority DESC, queued_at ASC, so a new run
 * lands behind every queued run whose priority is >= its own.
 */
export function expectedQueuePosition(queue: MtaasQueueEntry[], priority: number): number {
  return queue.filter((e) => e.state === 'QUEUED' && e.priority >= priority).length + 1;
}

// ---------------------------------------------------------------------------
// Helpers: run state / project
// ---------------------------------------------------------------------------

// Legacy pipeline jobs report STARTED/COMPLETED/ERROR; MTaaS uses QUEUED/RUNNING/SUCCEEDED/FAILED.
const LEGACY_STATE_MAP: Record<string, MtaasRunState> = {
  STARTED: 'RUNNING',
  INPROGRESS: 'RUNNING',
  COMPLETED: 'SUCCEEDED',
  SUCCESS: 'SUCCEEDED',
  ERROR: 'FAILED',
  CANCEL: 'CANCELLED',
  CANCELED: 'CANCELLED',
};

export function normalizeRunState(raw: string | null | undefined): MtaasRunState {
  const key = String(raw ?? '').trim().toUpperCase();
  if (LEGACY_STATE_MAP[key]) {
    return LEGACY_STATE_MAP[key];
  }
  const known: MtaasRunState[] = [...MTAAS_RUN_STATES, 'PENDING'];
  return known.find((s) => s === key) ?? 'PENDING';
}

/** Project id from the shell session, or null when no project is selected. Never guesses a default. */
export function sessionProjectId(): number | null {
  try {
    const raw = sessionStorage.getItem('project');
    const parsed = raw ? JSON.parse(raw) : null;
    const id = Number(parsed?.id ?? sessionStorage.getItem('projectId') ?? sessionStorage.getItem('CURRENTPRJID'));
    return Number.isFinite(id) && id > 0 ? id : null;
  } catch {
    return null;
  }
}

/** Same as sessionProjectId but 0 when unset, so a missing project never targets another project's data. */
export function currentProjectId(): number {
  return sessionProjectId() ?? 0;
}

/** A fresh key per submit attempt; the wizard reuses it only to retry the same unchanged request. */
export function newIdempotencyKey(): string {
  const c = (globalThis as { crypto?: Crypto }).crypto;
  if (c && typeof c.randomUUID === 'function') {
    return `train-${c.randomUUID()}`;
  }
  const rand = () => Math.random().toString(16).slice(2, 10);
  return `train-${Date.now().toString(16)}-${rand()}${rand()}`;
}

// ---------------------------------------------------------------------------
// Helpers: RFC 7807 problem details
// ---------------------------------------------------------------------------

export function isProblemDetails(value: unknown): value is MtaasProblemDetails {
  if (value === null || typeof value !== 'object') {
    return false;
  }
  const candidate = value as { status?: unknown; title?: unknown };
  return typeof candidate.status === 'number' && typeof candidate.title === 'string';
}

function normalizeProblem(problem: MtaasProblemDetails): MtaasProblemDetails {
  return {
    ...problem,
    title: problem.title || 'Unexpected error',
    detail: problem.detail || problem.title || 'Unexpected error',
  };
}

export function mapProblemDetails(error: unknown): MtaasProblemDetails {
  if (isProblemDetails(error)) {
    return normalizeProblem(error);
  }
  if (error instanceof Error) {
    return { title: 'Unexpected error', status: 0, detail: error.message || 'Unexpected error' };
  }
  if (error && typeof error === 'object') {
    const httpError = error as { status?: unknown; error?: unknown };
    const payload = httpError.error;
    if (isProblemDetails(payload)) {
      return normalizeProblem(payload);
    }
    const status = typeof httpError.status === 'number' ? httpError.status : 0;
    const detail =
      (payload && typeof payload === 'object' && 'message' in payload
        ? String((payload as { message?: unknown }).message)
        : undefined) ||
      (typeof payload === 'string' ? payload : undefined) ||
      `Request failed with status ${status}`;
    return { title: 'Unexpected error', status, detail };
  }
  if (typeof error === 'string' && error.length > 0) {
    return { title: 'Unexpected error', status: 0, detail: error };
  }
  return { title: 'Unexpected error', status: 0, detail: 'Unexpected error' };
}

export function isQuotaExceeded(problem: MtaasProblemDetails | null): boolean {
  if (!problem || problem.status !== 409) {
    return false;
  }
  if (problem.reason === 'QUOTA_EXCEEDED') {
    return true;
  }
  return `${problem.title ?? ''} ${problem.detail ?? ''}`.toLowerCase().includes('quota');
}

export function stepForFieldErrors(fieldErrors: MtaasFieldErrorMap): MtaasWizardStepKey | null {
  const key = Object.keys(fieldErrors ?? {})[0];
  if (!key) {
    return null;
  }
  if (key === 'params' || key.startsWith('params.')) {
    return 'parameters';
  }
  if (key === 'pipeline.datasetUri') {
    return 'dataset';
  }
  if (key === 'pipeline' || key.startsWith('pipeline.')) {
    return 'template';
  }
  if (key.startsWith('dataset') || key === 'displayName') {
    return 'dataset';
  }
  if (key.startsWith('resources') || key === 'computeTargetId' || key === 'connectionId' || key === 'priority') {
    return 'resources';
  }
  if (key === 'templateId' || key === 'templateVersion') {
    return 'template';
  }
  return null;
}

// ---------------------------------------------------------------------------
// Helpers: JSON-schema driven params form
// ---------------------------------------------------------------------------

export type MtaasSchemaFieldType = 'string' | 'number' | 'boolean' | 'enum';

export interface MtaasSchemaField {
  key: string;
  label: string;
  type: MtaasSchemaFieldType;
  required: boolean;
  description: string;
  placeholder: string;
  defaultValue: unknown;
  options: { value: unknown; label: string }[];
  constraints: string;
}

export function humanizeKey(key: string): string {
  const spaced = key
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .trim();
  if (!spaced) {
    return key;
  }
  return spaced
    .split(/\s+/)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

export function describeConstraints(prop: MtaasJsonSchemaProperty): string {
  const parts: string[] = [];
  if (prop.minimum != null) {
    parts.push(`min ${prop.minimum}`);
  }
  if (prop.maximum != null) {
    parts.push(`max ${prop.maximum}`);
  }
  if (prop.minLength != null) {
    parts.push(`min length ${prop.minLength}`);
  }
  if (prop.maxLength != null) {
    parts.push(`max length ${prop.maxLength}`);
  }
  if (prop.pattern) {
    parts.push(`pattern: ${prop.pattern}`);
  }
  if (prop.enum && prop.enum.length) {
    parts.push(`one of: ${prop.enum.join(', ')}`);
  }
  return parts.join(' | ');
}

function fieldTypeOf(prop: MtaasJsonSchemaProperty): MtaasSchemaFieldType {
  if (prop.type === 'boolean') {
    return 'boolean';
  }
  if (prop.enum && prop.enum.length) {
    return 'enum';
  }
  return prop.type === 'number' || prop.type === 'integer' ? 'number' : 'string';
}

export function schemaToFields(schema: MtaasJsonSchema | null | undefined): MtaasSchemaField[] {
  const required = schema?.required ?? [];
  const properties = schema?.properties ?? {};
  return Object.keys(properties).map((key) => {
    const prop = properties[key];
    return {
      key,
      label: prop.title || humanizeKey(key),
      type: fieldTypeOf(prop),
      required: required.includes(key),
      description: prop.description || '',
      placeholder: prop.examples?.length ? String(prop.examples[0]) : '',
      defaultValue: prop.default,
      options: (prop.enum ?? []).map((v, i) => ({ value: v, label: prop.enumNames?.[i] ?? String(v) })),
      constraints: describeConstraints(prop),
    };
  });
}

export function rangeValidator(min?: number, max?: number): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const value = control.value;
    if (value === null || value === undefined || value === '') {
      return null;
    }
    const numeric = Number(value);
    if (Number.isNaN(numeric)) {
      return null;
    }
    if (min != null && numeric < min) {
      return { min: { min } };
    }
    if (max != null && numeric > max) {
      return { max: { max } };
    }
    return null;
  };
}

export function enumValidator(allowed: unknown[]): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const value = control.value;
    if (value === null || value === undefined || value === '' || allowed.includes(value)) {
      return null;
    }
    return { enum: { allowed } };
  };
}

export function integerValidator(): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const value = control.value;
    if (value === null || value === undefined || value === '') {
      return null;
    }
    return Number.isInteger(Number(value)) ? null : { integer: true };
  };
}

/** Required that accepts false (Validators.required rejects only null/undefined/'' but boolean UIs need false). */
export function presentValidator(): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null =>
    control.value === null || control.value === undefined || control.value === '' ? { required: true } : null;
}

/** JSON Schema patterns are unanchored, unlike Validators.pattern with a string; match the backend. */
export function schemaPatternValidator(pattern: string): ValidatorFn {
  let regex: RegExp | null = null;
  try {
    regex = new RegExp(pattern, 'u');
  } catch {
    regex = null;
  }
  return (control: AbstractControl): ValidationErrors | null => {
    const value = control.value;
    if (!regex || value === null || value === undefined || value === '') {
      return null;
    }
    return regex.test(String(value)) ? null : { pattern: { requiredPattern: pattern } };
  };
}

export function schemaValidators(prop: MtaasJsonSchemaProperty, required: boolean): ValidatorFn[] {
  const validators: ValidatorFn[] = [];
  const kind = fieldTypeOf(prop);
  if (required) {
    validators.push(kind === 'boolean' ? presentValidator() : Validators.required);
  }
  const numeric = prop.type === 'number' || prop.type === 'integer';
  if (numeric) {
    validators.push(rangeValidator(prop.minimum, prop.maximum));
  }
  if (prop.type === 'integer') {
    validators.push(integerValidator());
  }
  if (kind === 'enum') {
    validators.push(enumValidator(prop.enum ?? []));
  } else if (kind === 'string') {
    if (prop.minLength != null) {
      validators.push(Validators.minLength(prop.minLength));
    }
    if (prop.maxLength != null) {
      validators.push(Validators.maxLength(prop.maxLength));
    }
    if (prop.pattern) {
      validators.push(schemaPatternValidator(prop.pattern));
    }
  }
  return validators;
}

export function defaultValueFor(field: MtaasSchemaField): unknown {
  if (field.defaultValue !== undefined) {
    return field.defaultValue;
  }
  switch (field.type) {
    case 'boolean':
      return false;
    case 'number':
      return null;
    case 'enum':
      return field.options[0]?.value ?? null;
    default:
      return '';
  }
}

export function buildSchemaFormGroup(schema: MtaasJsonSchema | null | undefined): FormGroup {
  const controls: Record<string, FormControl> = {};
  for (const field of schemaToFields(schema)) {
    const prop = schema?.properties?.[field.key] ?? {};
    controls[field.key] = new FormControl(defaultValueFor(field), schemaValidators(prop, field.required));
  }
  return new FormGroup(controls);
}

const VALIDATION_MESSAGES: Record<string, string> = {
  required: 'This field is required.',
  enum: 'Value is not one of the allowed options.',
  pattern: 'Value does not match the required format.',
  integer: 'Use a whole number.',
  server: 'The server rejected this value.',
};

export function messagesForField(control: AbstractControl | null, submitted: boolean): string[] {
  if (!control || control.valid || (!control.touched && !submitted)) {
    return [];
  }
  const errors = control.errors ?? {};
  return Object.keys(errors).map((key) => {
    switch (key) {
      case 'min':
        return `Value must be at least ${errors['min']?.min}.`;
      case 'max':
        return `Value must be at most ${errors['max']?.max}.`;
      case 'minlength':
        return `Use at least ${errors['minlength']?.requiredLength} characters.`;
      case 'maxlength':
        return `Use at most ${errors['maxlength']?.requiredLength} characters.`;
      case 'server': {
        const value = errors['server'];
        return Array.isArray(value) ? value.join(' ') : VALIDATION_MESSAGES['server'];
      }
      default:
        return VALIDATION_MESSAGES[key] ?? `Invalid value (${key}).`;
    }
  });
}

// ---------------------------------------------------------------------------
// Mock data
// ---------------------------------------------------------------------------

function mockParamSchema(): MtaasJsonSchema {
  return {
    type: 'object',
    properties: {
      epochs: { type: 'number', title: 'Epochs', default: 3, minimum: 1, maximum: 100 },
      learningRate: { type: 'number', title: 'Learning Rate', default: 0.001, minimum: 0.00001, maximum: 1 },
      batchSize: { type: 'number', title: 'Batch Size', default: 32, minimum: 1, maximum: 1024 },
      optimizer: { type: 'string', title: 'Optimizer', enum: ['adam', 'sgd', 'rmsprop'], default: 'adam' },
      useAmp: { type: 'boolean', title: 'Mixed Precision', default: false },
      seed: { type: 'number', title: 'Random Seed', default: 42 },
      description: { type: 'string', title: 'Notes', maxLength: 200 },
    },
    required: ['epochs', 'learningRate', 'batchSize', 'optimizer'],
  };
}

const MOCK_TEMPLATES: MtaasTemplate[] = [
  { id: 101, name: 'PyTorch Image Classifier', version: 3, framework: 'PYTORCH', enabled: true, description: 'Fine-tune a ResNet image classifier on your dataset.', defaultCpu: '4', defaultMemory: '16Gi', defaultGpus: 1, defaultGpuType: 'NVIDIA_T4', tags: ['vision', 'pytorch'], paramSchema: mockParamSchema() },
  { id: 102, name: 'Hugging Face Text Fine-Tune', version: 2, framework: 'HF', enabled: true, description: 'Fine-tune a transformer for text classification.', defaultCpu: '8', defaultMemory: '32Gi', defaultGpus: 1, defaultGpuType: 'NVIDIA_A100', tags: ['nlp', 'transformers'], paramSchema: mockParamSchema() },
  { id: 103, name: 'XGBoost Tabular Trainer', version: 1, framework: 'XGBOOST', enabled: true, description: 'Train a gradient-boosted model on tabular data.', defaultCpu: '2', defaultMemory: '8Gi', defaultGpus: 0, tags: ['tabular'], paramSchema: mockParamSchema() },
  { id: 104, name: 'Custom Experiment Runner', version: 1, framework: 'CUSTOM', enabled: false, description: 'Run a custom training script (currently disabled).', defaultCpu: '2', defaultMemory: '4Gi', defaultGpus: 0, tags: ['custom'], paramSchema: mockParamSchema() },
];
const MOCK_DATASETS: MtaasDataset[] = [
  { id: 'ds-cifar10', name: 'CIFAR-10', versions: ['v1', 'v2', 'v3'] },
  { id: 'ds-imdb', name: 'IMDB Reviews', versions: ['v1', 'v2'] },
  { id: 'ds-tabular-churn', name: 'Customer Churn', versions: ['v1'] },
];
const MOCK_COMPUTE_TARGETS: MtaasComputeTarget[] = [
  { id: 1, name: 'k8s-gpu-pool-a', available: true, gpuTypes: ['NVIDIA_T4', 'NVIDIA_A100'] },
  { id: 2, name: 'k8s-gpu-pool-b', available: true, gpuTypes: ['NVIDIA_A100', 'NVIDIA_H100'] },
  { id: 3, name: 'k8s-cpu-pool', available: false, gpuTypes: [] },
];
const MOCK_CONNECTIONS: MtaasConnection[] = [
  { id: 6393, name: 'ORGAKS-R54232', alias: 'AKS-REQ0762935-API', type: 'REST', computeTargetId: 1, computeTargetName: 'k8s-gpu-pool-a' },
  { id: 6394, name: 'ORGAKS-B', alias: 'AKS-GPU-B', type: 'REST', computeTargetId: 2, computeTargetName: 'k8s-gpu-pool-b' },
  { id: 6395, name: 'ORGS3-DATA', alias: 'Training bucket', type: 'S3', computeTargetId: null, computeTargetName: null },
];
const MOCK_RUN_COUNT = 26;
const MOCK_QUOTAS: Omit<MtaasQuota, 'projectId'>[] = [
  { computeTargetId: 1, maxConcurrentGpus: 4, priorityCeiling: 80 },
  { computeTargetId: 2, maxConcurrentGpus: 2, priorityCeiling: 60 },
  { computeTargetId: 3, maxConcurrentGpus: 0, priorityCeiling: 50 },
];
const MOCK_QUEUE: Omit<MtaasQueueEntry, 'projectId'>[] = [
  { runId: 'run-q-1', state: 'RUNNING', gpus: 1, priority: 50 },
  { runId: 'run-q-2', state: 'QUEUED', gpus: 2, priority: 70, queuePosition: 1 },
  { runId: 'run-q-3', state: 'QUEUED', gpus: 1, priority: 50, queuePosition: 2 },
  { runId: 'run-q-4', state: 'QUEUED', gpus: 1, priority: 20, queuePosition: 3 },
];

function paramDefaults(schema: MtaasJsonSchema | undefined): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const field of schemaToFields(schema)) {
    out[field.key] = defaultValueFor(field);
  }
  return out;
}

@Injectable()
export class MtaasService {
  // Live backend: /api/aip/training/* (see MTaaS-UI-API.md). Set true to fall back to mock data.
  private readonly USE_MOCK = false;
  private readonly submittedRuns: MtaasRunDetail[] = [];
  private readonly cancelledMock = new Set<string>();

  constructor(
    private http: HttpClient,
    @Inject('envi') private baseUrl: string,
    private datasetService: DatasetServices,
    private services: Services
  ) {}

  /** Training permissions from the user's authorities: training:run, capacity:admin (design: USM permissions). */
  getPermissions(): Observable<{ run: boolean; admin: boolean; capacityAdmin: boolean }> {
    if (this.USE_MOCK) {
      return of({ run: true, admin: true, capacityAdmin: true });
    }
    return this.services.getPermission('cip').pipe(
      map((authorities: string[]) => {
        const has = (p: string) => (authorities ?? []).includes(p);
        return { run: has('training:run'), admin: has('training:admin'), capacityAdmin: has('capacity:admin') };
      }),
      catchError(() => of({ run: false, admin: false, capacityAdmin: false }))
    );
  }

  getRuns(query: MtaasRunQuery): Observable<MtaasPage<MtaasRun>> {
    if (!this.USE_MOCK) {
      const params: Record<string, string | number> = {
        projectId: query.projectId ?? currentProjectId(),
        page: query.page,
        size: query.size,
      };
      if (query.state) {
        params['state'] = query.state;
      }
      if (query.templateId !== null && query.templateId !== undefined) {
        params['templateId'] = query.templateId;
      }
      if (query.targetId !== null && query.targetId !== undefined) {
        params['targetId'] = query.targetId;
      }
      if (query.pipelineName) {
        params['pipelineName'] = query.pipelineName;
      }
      return this.http
        .get<MtaasPage<MtaasRun>>(`${this.baseUrl}/training/runs`, { params })
        .pipe(map((page) => ({ ...page, content: page.content.map((r) => normalizeRun(r)) })));
    }
    return of(this.mockRuns(query)).pipe(delay(300));
  }

  getRun(runId: string): Observable<MtaasRunDetail> {
    if (!this.USE_MOCK) {
      return this.http
        .get<MtaasRunDetail>(`${this.baseUrl}/training/runs/${encodeURIComponent(runId)}`)
        .pipe(map((r) => ({ ...normalizeRun(r), attempts: r.attempts ?? [] })));
    }
    const found = this.allMockRuns().find((r) => r.runId === runId);
    if (!found) {
      const problem: MtaasProblemDetails = { title: 'Run not found', status: 404, detail: `No run with id ${runId}.` };
      return of(null).pipe(delay(300), switchMap(() => throwError(() => ({ status: 404, error: problem }))));
    }
    return of(found).pipe(delay(300));
  }

  getTemplates(): Observable<MtaasTemplate[]> {
    return this.USE_MOCK
      ? of(MOCK_TEMPLATES).pipe(delay(300))
      : this.http
          .get<MtaasTemplateDto[]>(`${this.baseUrl}/training/templates`)
          .pipe(map((list) => list.map(normalizeTemplate)));
  }

  getTrainingPipelines(): Observable<MtaasPipelineOption[]> {
    const org = sessionStorage.getItem('organization') ?? '';
    return this.http.get<MtaasPipelineOption[]>(`${this.baseUrl}/training/templates/pipelines`, { params: { org } });
  }

  getTemplate(id: number): Observable<MtaasTemplate> {
    if (!this.USE_MOCK) {
      return this.http
        .get<MtaasTemplateDto>(`${this.baseUrl}/training/templates/${id}`)
        .pipe(map(normalizeTemplate));
    }
    return of(MOCK_TEMPLATES.find((t) => t.id === id) ?? MOCK_TEMPLATES[0]).pipe(delay(300));
  }

  /**
   * GET /training/datasets?org: the organization's datasets, each with its current content fingerprint as the
   * version, which the run records for lineage. Errors propagate so the wizard can show them.
   */
  getDatasets(projectId?: number | null): Observable<MtaasDataset[]> {
    if (this.USE_MOCK) {
      return this.datasetService.getDatasetsByOrg(0, 500).pipe(
        map((list: any) =>
          (Array.isArray(list) ? list : list?.content ?? []).map((d: any) => ({
            id: d.name,
            name: d.alias || d.name,
            versions: [String(d.version ?? 'latest')],
          }))
        )
      );
    }
    const org = sessionStorage.getItem('organization') ?? '';
    const params: Record<string, string> = { org };
    if (projectId != null) {
      params['projectId'] = String(projectId);
    }
    return this.http
      .get<{ id: string; name: string; version: string; uri?: string | null; stageable?: boolean }[]>(`${this.baseUrl}/training/datasets`, { params })
      .pipe(
        map((list) =>
          (list ?? []).map((d) => ({
            id: d.id,
            name: d.name || d.id,
            versions: d.version ? [d.version] : [],
            uri: d.uri ?? null,
            stageable: d.stageable === true,
          }))
        )
      );
  }

  getComputeTargets(): Observable<MtaasComputeTarget[]> {
    return this.USE_MOCK
      ? of(MOCK_COMPUTE_TARGETS).pipe(delay(300))
      : this.http
          .get<MtaasComputeTargetDto[]>(`${this.baseUrl}/training/targets`)
          .pipe(map((list) => list.map(normalizeTarget)));
  }

  /**
   * GET /training/targets/connections?org: the organization's connections, each with the compute target it selects.
   * Uses the /training/targets/** path because the API gateway does not route /training/connections.
   */
  getConnections(): Observable<MtaasConnection[]> {
    if (this.USE_MOCK) {
      return of(MOCK_CONNECTIONS).pipe(delay(300));
    }
    const org = sessionStorage.getItem('organization') ?? '';
    return this.http
      .get<MtaasConnection[]>(`${this.baseUrl}/training/targets/connections`, { params: { org } })
      .pipe(map((list) => list ?? []));
  }

  /** GET /targets/{id}/cluster-info: live AKS server, node-pool and node data, read by the Python training executor. */
  getClusterInfo(targetId: number): Observable<MtaasClusterInfo> {
    if (!this.USE_MOCK) {
      return this.http.get<MtaasClusterInfo>(`${this.baseUrl}/training/targets/${targetId}/cluster-info`);
    }
    const target = MOCK_COMPUTE_TARGETS.find((c) => c.id === targetId);
    const pool: MtaasClusterPool = {
      pool: target?.name ?? 'gpupool', instanceType: 'Standard_NC24ads_A100_v4', gpuTypes: target?.gpuTypes ?? [],
      nodes: 2, readyNodes: 2, cpu: 47.8, memoryGi: 420, gpus: 2, gpusUsed: 1, gpusFree: 1,
    };
    return of<MtaasClusterInfo>({
      server: { clusterName: 'mock-aks', namespace: 'essedum-training', version: 'v1.30.3', platform: 'linux/amd64' },
      nodeCount: 2, readyNodes: 2, totalCpu: 47.8, totalMemoryGi: 420, totalGpus: 2, freeGpus: 1,
      gpuTypes: pool.gpuTypes, pools: [pool], nodes: [], fetchedAt: new Date().toISOString(),
    }).pipe(delay(300));
  }

  /** GET /training/targets/{id}/health: live connectivity of the runtime, available to all training users. */
  getTargetHealth(targetId: number): Observable<MtaasTargetHealth> {
    if (!this.USE_MOCK) {
      return this.http.get<MtaasTargetHealth>(`${this.baseUrl}/training/targets/${targetId}/health`);
    }
    const target = MOCK_COMPUTE_TARGETS.find((c) => c.id === targetId);
    const ok = target?.available !== false;
    return of<MtaasTargetHealth>({
      targetId,
      ok,
      checkedAt: new Date().toISOString(),
      reason: ok ? null : 'Runtime is disabled',
    }).pipe(delay(300));
  }

  /** GET /quotas?projectId: one gpu_quota row per compute target the project may use. */
  getQuotas(projectId: number): Observable<MtaasQuota[]> {
    if (!this.USE_MOCK) {
      return this.http.get<MtaasQuota[]>(`${this.baseUrl}/training/quotas`, { params: { projectId } });
    }
    return of(MOCK_QUOTAS.map((q) => ({ ...q, projectId }))).pipe(delay(300));
  }

  /** GET /queue?targetId: queued and running runs on the target, in admission order. */
  getQueue(targetId: number): Observable<MtaasQueueEntry[]> {
    if (!this.USE_MOCK) {
      return this.http
        .get<MtaasQueueEntry[]>(`${this.baseUrl}/training/queue`, { params: { targetId } })
        .pipe(map((list) => list.map((e) => ({ ...e, state: normalizeRunState(e.state), queuePosition: e.queuePosition ?? undefined }))));
    }
    const mine = currentProjectId();
    const mock = targetId === 1 ? MOCK_QUEUE : [];
    const submitted = this.submittedRuns
      .filter((r) => r.computeTargetId === targetId && r.state === 'QUEUED')
      .map((r) => ({ runId: r.runId, projectId: mine, state: r.state, gpus: r.gpus, priority: r.priority }));
    return of([...mock.map((e) => ({ ...e, projectId: mine })), ...submitted]).pipe(delay(300));
  }

  submitRun(request: MtaasSubmitRequest, idempotencyKey: string = newIdempotencyKey()): Observable<MtaasSubmitResponse> {
    if (!this.USE_MOCK) {
      // The caller keeps the key across retries of the same request, so a retry replays instead of creating a run.
      const body: MtaasSubmitRequest = {
        ...request,
        organization: request.organization || sessionStorage.getItem('organization') || undefined,
      };
      return this.http.post<MtaasSubmitResponse>(`${this.baseUrl}/training/runs`, body, {
        headers: { 'Idempotency-Key': idempotencyKey },
      });
    }
    // Demo hook: asking for more GPUs than the mock quota returns an RFC 7807 QUOTA_EXCEEDED conflict.
    const mockQuota = MOCK_QUOTAS.find((q) => q.computeTargetId === request.computeTargetId);
    if (request.resources.gpus > (mockQuota?.maxConcurrentGpus ?? 0)) {
      const problem: MtaasProblemDetails = {
        type: 'https://essedum.io/problems/quota-exceeded',
        title: 'Quota exceeded',
        status: 409,
        detail: `Requested ${request.resources.gpus} GPUs but the project quota on this target is ${mockQuota?.maxConcurrentGpus ?? 0}.`,
        reason: 'QUOTA_EXCEEDED',
      };
      return of(null).pipe(delay(300), switchMap(() => throwError(() => ({ status: 409, error: problem }))));
    }
    const template = MOCK_TEMPLATES.find((t) => t.id === request.templateId) ?? MOCK_TEMPLATES[0];
    const response: MtaasSubmitResponse = {
      runId: `run-${Date.now()}`,
      state: 'QUEUED',
      queuePosition: this.submittedRuns.length + 1 + MOCK_QUEUE.filter((e) => e.state === 'QUEUED' && e.priority >= request.priority).length,
      priority: request.priority,
    };
    const compute = MOCK_COMPUTE_TARGETS.find((c) => c.id === request.computeTargetId);
    this.submittedRuns.unshift({
      runId: response.runId,
      displayName: request.displayName,
      projectId: request.projectId,
      templateId: template.id,
      templateName: template.name,
      templateVersion: request.templateVersion,
      datasetId: request.dataset.id,
      datasetVersion: request.dataset.version,
      gpus: request.resources.gpus,
      gpuType: request.resources.gpuType,
      cpu: request.resources.cpu,
      memory: request.resources.memory,
      state: 'QUEUED',
      queuePosition: response.queuePosition ?? undefined,
      createdAt: new Date().toISOString(),
      computeTargetId: request.computeTargetId,
      computeTargetName: compute?.name ?? 'k8s-gpu-pool-a',
      connectionId: request.connectionId ?? null,
      connectionName: MOCK_CONNECTIONS.find((c) => c.id === request.connectionId)?.alias ?? null,
      priority: request.priority,
      params: request.params,
      attempts: [],
    });
    return of(response).pipe(delay(300));
  }

  /**
   * POST /runs/{id}/stop: a QUEUED run is cancelled in place; an active run is stopped on the executor first. The
   * server treats an already-cancelled run as success, so a retry with the same key is safe.
   */
  stopRun(runId: string, idempotencyKey: string = newIdempotencyKey()): Observable<MtaasActionResponse> {
    if (!this.USE_MOCK) {
      return this.http.post<MtaasActionResponse>(
        `${this.baseUrl}/training/runs/${encodeURIComponent(runId)}/stop`,
        null,
        { headers: { 'Idempotency-Key': idempotencyKey } }
      );
    }
    this.cancelledMock.add(runId);
    return of<MtaasActionResponse>({ state: 'CANCELLED' }).pipe(delay(300));
  }

  private allMockRuns(): MtaasRunDetail[] {
    const enabled = MOCK_TEMPLATES.filter((t) => t.enabled);
    const all: MtaasRunDetail[] = [...this.submittedRuns];
    for (let i = 0; i < MOCK_RUN_COUNT; i++) {
      const t = enabled[i % enabled.length];
      const ds = MOCK_DATASETS[i % MOCK_DATASETS.length];
      const state = MTAAS_RUN_STATES[i % MTAAS_RUN_STATES.length];
      const createdMs = Date.UTC(2026, 10, 24, 9, 0, 0) - i * 3600_000;
      const startedAt = new Date(createdMs + 60_000).toISOString();
      const finishedAt = new Date(createdMs + 20 * 60_000).toISOString();
      let attempts: MtaasRunAttempt[] = [];
      if (state === 'RUNNING') {
        attempts = [{ attempt: 1, state, startedAt }];
      } else if (state === 'SUCCEEDED' || state === 'CANCELLED') {
        attempts = [{ attempt: 1, state, startedAt, finishedAt }];
      } else if (state === 'FAILED') {
        attempts = [
          { attempt: 1, state, startedAt, finishedAt, message: 'Out of memory on worker node.' },
          { attempt: 2, state, startedAt: finishedAt, finishedAt: new Date(createdMs + 40 * 60_000).toISOString(), message: 'Out of memory on worker node.' },
        ];
      }
      all.push({
        runId: `run-${String(i + 1).padStart(4, '0')}`,
        displayName: `${t.name} run ${i + 1}`,
        projectId: (i % 2) + 1,
        templateId: t.id,
        templateName: t.name,
        templateVersion: t.version,
        datasetId: ds.id,
        datasetVersion: ds.versions[0],
        gpus: t.defaultGpus,
        gpuType: t.defaultGpuType,
        cpu: t.defaultCpu,
        memory: t.defaultMemory,
        state,
        queuePosition: state === 'QUEUED' ? (i % 8) + 1 : undefined,
        createdAt: new Date(createdMs).toISOString(),
        computeTargetId: MOCK_COMPUTE_TARGETS[i % 2].id,
        computeTargetName: MOCK_COMPUTE_TARGETS[i % 2].name,
        connectionId: MOCK_CONNECTIONS[i % 2].id,
        connectionName: MOCK_CONNECTIONS[i % 2].alias,
        priority: ((i % 5) + 1) * 10,
        params: paramDefaults(t.paramSchema),
        attempts,
      });
    }
    return all.map((r) =>
      this.cancelledMock.has(r.runId) ? { ...r, state: 'CANCELLED' as MtaasRunState, queuePosition: undefined } : r
    );
  }

  private mockRuns(query: MtaasRunQuery): MtaasPage<MtaasRun> {
    let filtered: MtaasRun[] = this.allMockRuns();
    if (query.state) {
      filtered = filtered.filter((r) => r.state === query.state);
    }
    if (query.templateId !== null && query.templateId !== undefined) {
      filtered = filtered.filter((r) => r.templateId === query.templateId);
    }
    if (query.targetId !== null && query.targetId !== undefined) {
      filtered = filtered.filter((r) => r.computeTargetId === query.targetId);
    }
    const size = query.size > 0 ? query.size : 8;
    const page = Math.max(0, query.page);
    const start = page * size;
    return {
      content: filtered.slice(start, start + size),
      totalElements: filtered.length,
      totalPages: Math.ceil(filtered.length / size),
      number: page,
      size,
    };
  }
}
