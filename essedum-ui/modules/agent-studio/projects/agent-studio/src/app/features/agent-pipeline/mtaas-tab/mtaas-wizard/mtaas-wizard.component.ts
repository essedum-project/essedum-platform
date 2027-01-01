import { ChangeDetectorRef, Component, Inject, OnInit, Optional, ViewChild } from '@angular/core';
import { AbstractControl, FormBuilder, FormGroup, ValidationErrors, Validators } from '@angular/forms';
import { merge } from 'rxjs';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { MatStepper } from '@angular/material/stepper';
import { Services } from '@essedum/shared-lib';
import {
  MtaasClusterInfo,
  MtaasComputeTarget,
  MtaasConnection,
  MtaasDataset,
  MtaasProblemDetails,
  MtaasQueueEntry,
  MtaasQuota,
  MtaasRunDetail,
  MtaasSchemaField,
  MtaasService,
  MtaasTemplate,
  MtaasPipelineOption,
  pipelineParamDefaults,
  pipelineEntrypointValid,
  MtaasWizardStepKey,
  MTAAS_DATA_URI_PARAM,
  MTAAS_PRIORITY_DEFAULT,
  MTAAS_PRIORITY_MAX,
  MtaasSubmitRequest,
  buildSchemaFormGroup,
  effectivePriority,
  expectedQueuePosition,
  isQuotaExceeded,
  newIdempotencyKey,
  queuedCount,
  sessionProjectId,
  usedGpusFor,
  mapProblemDetails,
  schemaToFields,
  stepForFieldErrors,
} from '../mtaas.service';

export interface MtaasWizardData {
  templateId?: number;
  clone?: MtaasRunDetail;
  /** Set when opened from a pipeline's Monitor tab so the run is linked to it. */
  pipelineName?: string;
  pipelineMode?: boolean;
}

const FRAMEWORK_ICONS: Record<string, string> = {
  PYTORCH: 'local_fire_department',
  HF: 'psychology',
  XGBOOST: 'account_tree',
  CUSTOM: 'code',
};

// Kubernetes-style quantities: CPU "4", "500m", "2.5"; memory "16Gi", "512Mi", "1G".
const CPU_PATTERN = /^\d+(\.\d+)?m?$/;
const MEMORY_PATTERN = /^\d+(\.\d+)?(Ki|Mi|Gi|Ti|K|M|G|T)?$/;
// Same limit as the Python executor (jobspec.validate) and ICIP submit.
const MAX_GPUS = 64;

/** A quantity that parses but is zero ("0", "0m", "0Gi") would give the pod no CPU or memory. */
function positiveQuantity(control: AbstractControl): ValidationErrors | null {
  const match = /^(\d+(\.\d+)?)/.exec(String(control.value ?? ''));
  return match && Number(match[1]) <= 0 ? { positive: true } : null;
}

function jsonObject(control: AbstractControl): ValidationErrors | null {
  try {
    const value: unknown = JSON.parse(String(control.value));
    return value !== null && typeof value === 'object' && !Array.isArray(value) ? null : { jsonObject: true };
  } catch {
    return { jsonObject: true };
  }
}

const STEP_INDEX: Record<MtaasWizardStepKey, number> = {
  template: 0,
  dataset: 1,
  parameters: 1,
  resources: 2,
  review: 3,
};

@Component({
  selector: 'app-mtaas-wizard',
  templateUrl: './mtaas-wizard.component.html',
  styleUrls: ['./mtaas-wizard.component.scss'],
  standalone: false,
})
export class MtaasWizardComponent implements OnInit {
  @ViewChild('stepper') stepper?: MatStepper;

  templates: MtaasTemplate[] = [];
  pipelineMode = false;
  pipelines: MtaasPipelineOption[] = [];
  pipelinesLoading = false;
  pipelinesError: string | null = null;
  pipelineForm: FormGroup;
  datasets: MtaasDataset[] = [];
  computeTargets: MtaasComputeTarget[] = [];
  connections: MtaasConnection[] = [];
  connectionsError: string | null = null;
  quotas: MtaasQuota[] = [];
  queue: MtaasQueueEntry[] = [];
  clusterInfo: MtaasClusterInfo | null = null;
  clusterInfoLoading = false;
  clusterInfoError: string | null = null;
  canRun = false;
  permissionsLoaded = false;
  paramFields: MtaasSchemaField[] = [];
  loaded = false;
  submitting = false;
  submitted = false;
  problem: MtaasProblemDetails | null = null;
  datasetsError: string | null = null;
  quotaError: string | null = null;
  quotasLoaded = false;
  queueError: string | null = null;
  targetsError: string | null = null;
  templateError: string | null = null;
  /** Set when the server says the template changed since it was loaded (409 STATE_CONFLICT). */
  templateChanged = false;

  readonly priorityMax = MTAAS_PRIORITY_MAX;
  readonly maxGpus = MAX_GPUS;
  readonly projectId = sessionProjectId();

  /** Reused only to retry the identical request (network / 5xx); any edit starts a new key. */
  private submitKey: string | null = null;

  templateForm: FormGroup;
  dataParamsForm: FormGroup;
  resourcesForm: FormGroup;

  constructor(
    private fb: FormBuilder,
    private mtaas: MtaasService,
    private services: Services,
    private cdr: ChangeDetectorRef,
    public dialogRef: MatDialogRef<MtaasWizardComponent>,
    @Optional() @Inject(MAT_DIALOG_DATA) private data: MtaasWizardData | null
  ) {}

  ngOnInit(): void {
    this.pipelineMode = !!this.data?.pipelineMode || !!this.data?.clone?.pipeline;
    this.pipelineForm = this.fb.group({
      name: ['', Validators.required],
      entrypoint: ['', Validators.required],
      mode: ['SCRIPT', Validators.required],
      paramsJson: ['{}', [Validators.required, jsonObject]],
    });
    this.templateForm = this.fb.group({ templateId: [null, Validators.required] });

    this.dataParamsForm = this.fb.group({
      displayName: ['', [Validators.required, Validators.pattern(/^[a-zA-Z0-9 _-]+$/)]],
      datasetId: ['', Validators.required],
      datasetVersion: ['', Validators.required],
      params: this.fb.group({}),
    });

    this.resourcesForm = this.fb.group({
      connectionId: [null],
      computeTargetId: [null, Validators.required],
      gpus: [0, [Validators.required, Validators.min(0), Validators.max(MAX_GPUS), Validators.pattern(/^\d+$/)]],
      gpuType: [''],
      cpu: ['', [Validators.required, Validators.pattern(CPU_PATTERN), positiveQuantity]],
      memory: ['', [Validators.required, Validators.pattern(MEMORY_PATTERN), positiveQuantity]],
      priority: [MTAAS_PRIORITY_DEFAULT, [Validators.required, Validators.min(0), Validators.max(MTAAS_PRIORITY_MAX), Validators.pattern(/^\d+$/)]],
    });

    this.dataParamsForm.get('datasetId').valueChanges.subscribe(() => {
      const versions = this.datasetVersions;
      this.dataParamsForm.patchValue({ datasetVersion: versions.length === 1 ? versions[0] : '' });
    });
    merge(this.templateForm.valueChanges, this.dataParamsForm.valueChanges, this.resourcesForm.valueChanges, this.pipelineForm.valueChanges)
      .subscribe(() => (this.submitKey = null));

    this.mtaas.getDatasets(this.projectId).subscribe({
      next: (d) => {
        this.datasets = d;
        this.datasetsError = null;
        this.applyPipelineDataset();
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        this.datasets = [];
        this.datasetsError = `Datasets could not be loaded: ${mapProblemDetails(err).detail}`;
        this.cdr.markForCheck();
      },
    });
    this.mtaas.getPermissions().subscribe((p) => {
      this.canRun = p.run;
      this.permissionsLoaded = true;
      this.cdr.markForCheck();
    });
    if (this.projectId != null) {
      this.mtaas.getQuotas(this.projectId).subscribe({
        next: (q) => {
          this.quotas = q ?? [];
          this.quotasLoaded = true;
          this.quotaError = null;
          this.applyPriorityCeiling();
        },
        error: (err: unknown) => {
          this.quotas = [];
          this.quotasLoaded = false;
          this.quotaError = `GPU quota could not be loaded: ${mapProblemDetails(err).detail}`;
          this.cdr.markForCheck();
        },
      });
    }
    this.resourcesForm.get('connectionId').valueChanges.subscribe((id) => this.onConnectionChange(id));
    this.resourcesForm.get('computeTargetId').valueChanges.subscribe((id) => {
      // A linked connection belongs to its own target; picking another target drops it.
      const linked = this.selectedConnection?.computeTargetId;
      if (linked != null && linked !== id) {
        this.resourcesForm.patchValue({ connectionId: null }, { emitEvent: false });
      }
      this.onTargetChange(id);
    });
    this.resourcesForm.get('priority').valueChanges.subscribe(() => this.cdr.markForCheck());
    this.mtaas.getComputeTargets().subscribe({
      next: (c) => {
        this.computeTargets = c;
        this.targetsError = null;
        const usable = c.filter((t) => t.available);
        if (usable.length === 1 && this.resourcesForm.value.computeTargetId == null) {
          this.resourcesForm.patchValue({ computeTargetId: usable[0].id });
        }
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        this.computeTargets = [];
        this.targetsError = `Compute targets could not be loaded: ${mapProblemDetails(err).detail}`;
        this.cdr.markForCheck();
      },
    });
    this.mtaas.getConnections().subscribe({
      next: (list) => {
        this.connections = list;
        this.connectionsError = null;
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        this.connections = [];
        this.connectionsError = `Connections could not be loaded: ${mapProblemDetails(err).detail}`;
        this.cdr.markForCheck();
      },
    });
    this.loadTemplates();
    if (this.pipelineMode) {
      this.loadPipelines();
    }
  }

  setPipelineMode(enabled: boolean): void {
    this.pipelineMode = enabled;
    this.submitKey = null;
    if (enabled) {
      this.paramsForm.disable();
    } else {
      this.paramsForm.enable();
    }
    if (enabled && !this.pipelines.length) {
      this.loadPipelines();
    }
  }

  loadPipelines(): void {
    this.pipelinesLoading = true;
    this.pipelinesError = null;
    this.mtaas.getTrainingPipelines().subscribe({
      next: (pipelines) => {
        this.pipelines = pipelines;
        this.pipelinesLoading = false;
        const clone = this.data?.clone;
        if (clone?.pipeline) {
          this.pipelineForm.patchValue({
            ...clone.pipeline, paramsJson: JSON.stringify(clone.params ?? {}, null, 2),
          });
        }
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        this.pipelinesLoading = false;
        this.pipelinesError = `Training pipelines could not be loaded: ${mapProblemDetails(err).detail}`;
        this.cdr.markForCheck();
      },
    });
  }

  get selectedPipeline(): MtaasPipelineOption | undefined {
    return this.pipelines.find((p) => p.name === this.pipelineForm?.value.name);
  }

  get pipelinePythonFiles(): string[] {
    return this.selectedPipeline?.files.filter((f) => f.endsWith('.py')) ?? [];
  }

  get pipelineSourceValid(): boolean {
    return !!this.selectedPipeline && pipelineEntrypointValid(
      String(this.pipelineForm.value.entrypoint ?? ''), this.pipelineForm.value.mode, this.selectedPipeline.files);
  }

  selectPipeline(name: string): void {
    const pipeline = this.pipelines.find((p) => p.name === name);
    if (!pipeline) {
      return;
    }
    this.pipelineForm.patchValue({
      name, mode: 'SCRIPT', entrypoint: '',
      paramsJson: JSON.stringify(pipelineParamDefaults(pipeline.settings), null, 2),
    });
    const files = pipeline.files.filter((f) => f.endsWith('.py'));
    if (files.length === 1) {
      this.pipelineForm.patchValue({ entrypoint: files[0] });
    }
    this.dataParamsForm.patchValue({ displayName: pipeline.alias || pipeline.name });
    this.applyPipelineDataset();
    const useGpu = pipeline.settings['useGpu'];
    if (typeof useGpu === 'boolean') {
      this.resourcesForm.patchValue({ gpus: useGpu ? Math.max(1, Number(this.resourcesForm.value.gpus)) : 0 });
    }
  }

  private applyPipelineDataset(): void {
    if (!this.pipelineMode || this.data?.clone) {
      return;
    }
    const saved = this.selectedPipeline?.settings['dataset'];
    const dataset = this.datasets.find((d) => d.id === saved || d.name === saved);
    if (dataset) {
      this.dataParamsForm.patchValue({ datasetId: dataset.id });
    }
  }

  /** Unlinked connections run on the chosen compute target; a linked one must have an available target. */
  isConnectionUsable(c: MtaasConnection): boolean {
    return c.computeTargetId == null || !!this.computeTargets.find((t) => t.id === c.computeTargetId)?.available;
  }

  connectionHint(c: MtaasConnection): string {
    if (c.computeTargetId == null) {
      return c.type;
    }
    return this.isConnectionUsable(c) ? c.computeTargetName ?? '' : `${c.computeTargetName ?? 'target'} unavailable`;
  }

  /** The selected connection is linked to a compute target, which the target dropdown then shows. */
  get targetFromConnection(): boolean {
    return this.selectedConnection?.computeTargetId != null;
  }

  get selectedConnection(): MtaasConnection | undefined {
    return this.connections.find((c) => c.id === this.resourcesForm?.value.connectionId);
  }

  get selectedConnectionName(): string {
    const c = this.selectedConnection;
    return c ? c.alias || c.name : '';
  }

  /** A connection linked to a compute target selects that target; an unlinked one keeps the chosen target. */
  private onConnectionChange(connectionId: number | null): void {
    const target = this.connections.find((c) => c.id === connectionId)?.computeTargetId;
    if (target != null && this.resourcesForm.value.computeTargetId !== target) {
      this.resourcesForm.patchValue({ computeTargetId: target });
    }
  }

  /** (Re)loads the catalog; used on open and after a 404 / version-conflict on submit. */
  loadTemplates(): void {
    this.loaded = false;
    this.mtaas.getTemplates().subscribe({
      next: (t) => {
        this.templates = t;
        this.loaded = true;
        this.preselect();
        this.cdr.markForCheck();
      },
      error: (err) => {
        this.loaded = true;
        this.problem = mapProblemDetails(err);
        this.cdr.markForCheck();
      },
    });
  }

  get paramsForm(): FormGroup {
    return this.dataParamsForm.get('params') as FormGroup;
  }

  get selectedTemplate(): MtaasTemplate | undefined {
    return this.templates.find((t) => t.id === this.templateForm.value.templateId);
  }

  get datasetVersions(): string[] {
    return this.datasets.find((d) => d.id === this.dataParamsForm.value.datasetId)?.versions ?? [];
  }

  /** GPU types the live cluster reports win; the target's configured list is the fallback. */
  get gpuTypes(): string[] {
    const live = this.clusterInfo?.gpuTypes ?? [];
    if (live.length) {
      return live;
    }
    return this.computeTargets.find((c) => c.id === this.resourcesForm.value.computeTargetId)?.gpuTypes ?? [];
  }

  /** gpu_quota of this project on the selected target. */
  get quota(): MtaasQuota | null {
    const id = this.resourcesForm?.value.computeTargetId;
    return this.quotas.find((q) => q.computeTargetId === id) ?? null;
  }

  get usedGpus(): number {
    return usedGpusFor(this.queue, this.projectId);
  }

  get queuedRuns(): number {
    return queuedCount(this.queue);
  }

  /** Where a run submitted now would sit in the queue, or null before a target is chosen. */
  get expectedPosition(): number | null {
    return this.resourcesForm?.value.computeTargetId == null
      ? null
      : expectedQueuePosition(this.queue, Number(this.resourcesForm.value.priority) || 0);
  }

  get priorityCeiling(): number {
    return this.quota?.priorityCeiling ?? MTAAS_PRIORITY_MAX;
  }

  /** GPUs the project has free right now (quota minus in use), or null if quota is unknown. */
  get gpusAvailable(): number | null {
    return this.quota ? Math.max(0, this.quota.maxConcurrentGpus - this.usedGpus) : null;
  }

  /** Requesting more GPUs than the project quota can never fit, so the run is rejected up front. */
  get gpuQuotaError(): string | null {
    const requested = Number(this.resourcesForm?.value.gpus ?? 0);
    if (this.quota && requested > this.quota.maxConcurrentGpus) {
      return `Exceeds the project GPU quota of ${this.quota.maxConcurrentGpus}.`;
    }
    return null;
  }

  /** Between free and quota the run is accepted but will wait in the queue. */
  get gpuQueueHint(): string | null {
    const requested = Number(this.resourcesForm?.value.gpus ?? 0);
    const free = this.gpusAvailable;
    if (free !== null && requested > free && !this.gpuQuotaError) {
      return `Only ${free} GPU(s) free now; the run will queue until capacity is released.`;
    }
    return null;
  }

  /** A target that advertises GPU types needs one picked when GPUs are requested. */
  get gpuTypeMissing(): boolean {
    const r = this.resourcesForm?.value;
    return Number(r?.gpus ?? 0) > 0 && this.gpuTypes.length > 0 && !r?.gpuType;
  }

  /** ICIP rejects a submit when the project has no gpu_quota row for the target. */
  get quotaMissing(): boolean {
    return this.quotasLoaded && this.resourcesForm?.value.computeTargetId != null && !this.quota;
  }

  /** A version that is not the dataset's current one (e.g. cloned from an older run) cannot be staged. */
  get datasetVersionStale(): boolean {
    const v = this.dataParamsForm?.value.datasetVersion;
    const id = this.dataParamsForm?.value.datasetId;
    return !!v && !!id && this.datasets.some((d) => d.id === id) && !this.datasetVersions.includes(v);
  }

  /**
   * Set when the selected dataset has no data the trainer can read: nothing in training storage and not a file in
   * S3/MinIO storage that the server can copy there when the run is submitted.
   */
  get datasetLocationProblem(): string | null {
    const dataset = this.datasets.find((d) => d.id === this.dataParamsForm?.value.datasetId);
    if (
      !this.paramsForm?.get(MTAAS_DATA_URI_PARAM) ||
      !dataset ||
      dataset.uri ||
      dataset.stageable ||
      this.paramsForm.value['demo_data'] === true
    ) {
      return null;
    }
    return `${dataset.name} is not a file in S3/MinIO storage and has no data files in training storage. Pick another dataset, or use built-in demo data.`;
  }

  get selectedDatasetName(): string {
    const id = this.dataParamsForm?.value.datasetId;
    return this.datasets.find((d) => d.id === id)?.name ?? id ?? '';
  }

  get selectedTargetName(): string {
    const id = this.resourcesForm?.value.computeTargetId;
    return this.computeTargets.find((c) => c.id === id)?.name ?? (id == null ? '' : String(id));
  }

  /** Reasons the run cannot be submitted, shown on the review step. */
  get blockers(): string[] {
    const out: string[] = [];
    if (this.pipelineMode) {
      if (this.pipelinesError) {
        out.push(this.pipelinesError);
      }
      if (!this.selectedPipeline) {
        out.push('Select a saved training pipeline in this project.');
      } else if (!this.pipelineSourceValid) {
        out.push('Select a saved .py file for SCRIPT mode, or saved.py:function for SDK mode.');
      }
    }
    if (this.projectId == null) {
      out.push('No project is selected. Pick a project in the shell and reopen the wizard.');
    }
    if (!this.permissionsLoaded) {
      out.push('Checking your training permissions...');
    } else if (!this.canRun) {
      out.push('You need the training:run permission to submit runs.');
    }
    if (this.quotaError) {
      out.push(this.quotaError);
    }
    if (this.selectedConnection && !this.isConnectionUsable(this.selectedConnection)) {
      out.push(`Connection ${this.selectedConnectionName} is ${this.connectionHint(this.selectedConnection)}. Pick another connection.`);
    }
    if (this.quotaMissing) {
      out.push('Your project has no GPU quota on this compute target. Ask a capacity admin to add one.');
    }
    if (this.gpuQuotaError) {
      out.push(this.gpuQuotaError);
    }
    if (this.gpuTypeMissing) {
      out.push('Pick a GPU type when requesting GPUs.');
    }
    if (this.datasetVersionStale) {
      out.push('The dataset version is no longer current. Pick the dataset again to use its latest version.');
    }
    if (this.datasetLocationProblem) {
      out.push(this.datasetLocationProblem);
    }
    if (this.templateChanged) {
      out.push('The template changed since it was loaded. Reload the template to continue.');
    }
    return out;
  }

  get allValid(): boolean {
    return (
      this.templateForm.valid &&
      this.dataParamsForm.valid &&
      this.resourcesForm.valid &&
      (!this.pipelineMode || this.pipelineForm.valid) &&
      this.blockers.length === 0
    );
  }

  /** Exactly what is sent to POST /training/runs, also shown on the review step. */
  get request(): MtaasSubmitRequest | null {
    const template = this.selectedTemplate;
    if (!template || this.projectId == null || (this.pipelineMode && this.pipelineForm.invalid)) {
      return null;
    }
    const d = this.dataParamsForm.value;
    const r = this.resourcesForm.value;
    const gpus = Number(r.gpus) || 0;
    return {
      projectId: this.projectId,
      templateId: template.id,
      templateVersion: template.version,
      computeTargetId: r.computeTargetId,
      connectionId: r.connectionId ?? undefined,
      displayName: d.displayName,
      dataset: { id: d.datasetId, version: d.datasetVersion },
      params: this.pipelineMode ? JSON.parse(this.pipelineForm.value.paramsJson) : d.params,
      resources: { gpus, gpuType: gpus > 0 && r.gpuType ? r.gpuType : undefined, cpu: r.cpu, memory: r.memory },
      priority: effectivePriority(r.priority, this.priorityCeiling),
      pipelineName: this.pipelineMode ? this.pipelineForm.value.name : this.data?.pipelineName || undefined,
      // The dataset chosen above is always the run's data; the server stages it (no explicit file URI).
      pipeline: this.pipelineMode ? {
        name: this.pipelineForm.value.name,
        entrypoint: this.pipelineForm.value.entrypoint,
        mode: this.pipelineForm.value.mode,
      } : undefined,
    };
  }

  get requestPreview(): string {
    return JSON.stringify(this.request, null, 2);
  }

  private onTargetChange(targetId: number | null): void {
    this.queue = [];
    this.queueError = null;
    const gpuType = this.resourcesForm.value.gpuType;
    const configured = this.computeTargets.find((c) => c.id === targetId)?.gpuTypes ?? [];
    if (gpuType && !configured.includes(gpuType)) {
      this.resourcesForm.patchValue({ gpuType: '' }, { emitEvent: false });
    }
    this.loadClusterInfo(targetId);
    if (targetId == null) {
      return;
    }
    this.mtaas.getQueue(targetId).subscribe({
      next: (q) => {
        if (this.resourcesForm.value.computeTargetId === targetId) {
          this.queue = q;
          this.cdr.markForCheck();
        }
      },
      error: (err: unknown) => {
        if (this.resourcesForm.value.computeTargetId === targetId) {
          this.queue = [];
          this.queueError = `Queue could not be loaded: ${mapProblemDetails(err).detail}`;
          this.cdr.markForCheck();
        }
      },
    });
    this.applyPriorityCeiling();
  }

  /** Live AKS server info for the target, read by the Python training executor through ICIP. */
  loadClusterInfo(targetId: number | null): void {
    this.clusterInfo = null;
    this.clusterInfoError = null;
    if (targetId == null) {
      this.clusterInfoLoading = false;
      return;
    }
    this.clusterInfoLoading = true;
    this.mtaas.getClusterInfo(targetId).subscribe({
      next: (info) => {
        if (this.resourcesForm.value.computeTargetId !== targetId) {
          return;
        }
        this.clusterInfo = info;
        this.clusterInfoLoading = false;
        const gpuType = this.resourcesForm.value.gpuType;
        if (gpuType && info.gpuTypes?.length && !info.gpuTypes.includes(gpuType)) {
          this.resourcesForm.patchValue({ gpuType: '' });
        }
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        if (this.resourcesForm.value.computeTargetId !== targetId) {
          return;
        }
        this.clusterInfoLoading = false;
        const problem = mapProblemDetails(err);
        this.clusterInfoError = `Cluster info unavailable: ${problem.detail || problem.title}`;
        this.cdr.markForCheck();
      },
    });
  }

  /** Priority is capped by the quota's ceiling so a project cannot jump the queue with 100. */
  private applyPriorityCeiling(): void {
    const control = this.resourcesForm?.get('priority');
    if (!control) {
      return;
    }
    control.setValidators([
      Validators.required,
      Validators.min(0),
      Validators.max(this.priorityCeiling),
      Validators.pattern(/^\d+$/),
    ]);
    control.updateValueAndValidity({ emitEvent: false });
    this.cdr.markForCheck();
  }

  iconFor(template: MtaasTemplate): string {
    return FRAMEWORK_ICONS[template.framework] ?? 'model_training';
  }

  selectTemplate(template: MtaasTemplate): void {
    if (template.enabled) {
      this.applyTemplate(template);
    }
  }

  cancel(): void {
    this.dialogRef.close();
  }

  submit(): void {
    const template = this.selectedTemplate;
    this.submitted = true;
    if (this.submitting || !template || !this.allValid) {
      this.paramsForm.markAllAsTouched();
      return;
    }
    if (sessionProjectId() !== this.projectId) {
      this.problem = {
        title: 'Project changed',
        status: 0,
        detail: 'The selected project changed after this wizard opened. Close it and start again in the new project.',
      };
      return;
    }
    const request = this.request;
    if (!request) {
      return;
    }
    this.submitKey = this.submitKey ?? newIdempotencyKey();
    this.submitting = true;
    this.problem = null;
    this.mtaas.submitRun(request, this.submitKey).subscribe({
      next: (res) => {
        this.submitKey = null;
        this.services.message(`MTaaS run ${res.runId} submitted (${res.state}).`, 'success');
        this.dialogRef.close({ run: res });
      },
      error: (err: unknown) => {
        this.submitting = false;
        this.problem = mapProblemDetails(err);
        this.handleSubmitProblem(this.problem);
        this.cdr.markForCheck();
      },
    });
  }

  /** Re-fetches the selected template after a version conflict, keeping the user's entries where they still fit. */
  reloadTemplate(): void {
    const summary = this.selectedTemplate;
    if (!summary) {
      this.loadTemplates();
      return;
    }
    const keep = {
      data: this.dataParamsForm.getRawValue(),
      resources: this.resourcesForm.getRawValue(),
    };
    this.applyTemplate(summary, undefined, keep);
  }

  /** Network / 5xx: keep values and the key (a retry replays). 4xx: the request must change, so a new key. */
  private handleSubmitProblem(problem: MtaasProblemDetails): void {
    const retryable = problem.status === 0 || problem.status >= 500;
    if (!retryable) {
      this.submitKey = null;
    }
    if (isQuotaExceeded(problem)) {
      const gpus = this.resourcesForm.get('gpus');
      gpus?.setErrors({ server: [problem.detail || 'Exceeds the project GPU quota.'] });
      gpus?.markAsTouched();
      this.goToStep('resources');
      return;
    }
    if (problem.status === 409 && (problem.reason === 'STATE_CONFLICT' || /template is now version/i.test(problem.detail ?? ''))) {
      this.templateChanged = true;
      return;
    }
    if (problem.status === 404 && /template/i.test(`${problem.title} ${problem.detail}`)) {
      this.templateForm.patchValue({ templateId: null });
      this.loadTemplates();
      this.goToStep('template');
      return;
    }
    this.showServerErrors(problem);
  }

  private goToStep(step: MtaasWizardStepKey): void {
    if (this.stepper) {
      this.stepper.selectedIndex = STEP_INDEX[step];
    }
  }

  private preselect(): void {
    const wanted = this.data?.clone?.templateId ?? this.data?.templateId;
    const template = this.templates.find((t) => t.id === wanted && t.enabled);
    if (template) {
      this.applyTemplate(template, this.data?.clone);
    }
  }

  private applyTemplate(
    summary: MtaasTemplate,
    clone?: MtaasRunDetail,
    keep?: { data: Record<string, any>; resources: Record<string, any> }
  ): void {
    this.templateError = null;
    this.mtaas.getTemplate(summary.id).subscribe({
      next: (template) => {
        this.templateForm.patchValue({ templateId: template.id });
        const idx = this.templates.findIndex((t) => t.id === template.id);
        if (idx >= 0) {
          this.templates[idx] = template;
        }
        this.templateChanged = false;
        this.paramFields = schemaToFields(template.paramSchema).filter((f) => f.key !== MTAAS_DATA_URI_PARAM);
        this.dataParamsForm.setControl('params', buildSchemaFormGroup(template.paramSchema));
        if (this.pipelineMode) {
          this.paramsForm.disable();
        }
        this.resourcesForm.patchValue({
          gpus: template.defaultGpus,
          gpuType: template.defaultGpuType ?? '',
          cpu: template.defaultCpu,
          memory: template.defaultMemory,
        });
        const useGpu = this.selectedPipeline?.settings['useGpu'];
        if (this.pipelineMode && typeof useGpu === 'boolean') {
          this.resourcesForm.patchValue({ gpus: useGpu ? Math.max(1, template.defaultGpus) : 0 });
        }
        if (keep) {
          const { params, ...data } = keep.data;
          this.dataParamsForm.patchValue(data, { emitEvent: false });
          this.paramsForm.patchValue(params ?? {});
          this.resourcesForm.patchValue(keep.resources);
          this.dataParamsForm.updateValueAndValidity();
        } else if (clone) {
          this.applyClone(clone);
        }
        if (!keep && (clone || this.data?.templateId === template.id)) {
          setTimeout(() => this.stepper?.next());
        }
        this.cdr.markForCheck();
      },
      error: (err: unknown) => {
        this.templateError = `Template could not be loaded: ${mapProblemDetails(err).detail}`;
        this.cdr.markForCheck();
      },
    });
  }

  private applyClone(run: MtaasRunDetail): void {
    const name = `${run.displayName || run.runId}-copy`.replace(/[^a-zA-Z0-9 _-]/g, '-');
    this.dataParamsForm.patchValue({ displayName: name, datasetId: run.datasetId });
    // Keep the cloned version even if it is no longer current; datasetVersionStale then asks for a re-pick.
    this.dataParamsForm.patchValue({ datasetVersion: run.datasetVersion });
    this.paramsForm.patchValue(run.params ?? {});
    this.resourcesForm.patchValue({
      computeTargetId: run.computeTargetId ?? null,
      connectionId: run.connectionId ?? null,
      gpus: run.gpus,
      gpuType: run.gpuType ?? '',
      cpu: run.cpu,
      memory: run.memory,
      priority: run.priority,
    });
  }

  private showServerErrors(problem: MtaasProblemDetails): void {
    const fieldErrors = problem.fieldErrors ?? {};
    for (const key of Object.keys(fieldErrors)) {
      const control = this.controlForField(key);
      control?.setErrors({ server: fieldErrors[key] });
      control?.markAsTouched();
    }
    const step = stepForFieldErrors(fieldErrors);
    if (step) {
      this.goToStep(step);
    }
  }

  private controlForField(key: string) {
    if (key.startsWith('pipeline.')) {
      return this.pipelineForm.get(key.slice('pipeline.'.length));
    }
    if (key === 'templateId' || key === 'templateVersion') {
      return this.templateForm.get('templateId');
    }
    if (key.startsWith('params.')) {
      return this.paramsForm.get(key.slice('params.'.length));
    }
    if (key.startsWith('resources.')) {
      return this.resourcesForm.get(key.slice('resources.'.length));
    }
    const aliases: Record<string, string> = { 'dataset.id': 'datasetId', 'dataset.version': 'datasetVersion' };
    const name = aliases[key] ?? key;
    return this.dataParamsForm.get(name) ?? this.resourcesForm.get(name);
  }
}
