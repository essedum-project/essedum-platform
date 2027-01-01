import { ChangeDetectorRef, Component, EventEmitter, HostListener, OnDestroy, OnInit, Output } from '@angular/core';
import { forkJoin, Observable, of, Subject, timer } from 'rxjs';
import { catchError, map, switchMap, takeUntil, tap } from 'rxjs/operators';
import {
  mapProblemDetails,
  MtaasClusterInfo,
  MtaasClusterNode,
  MtaasComputeTarget,
  MtaasQueueEntry,
  MtaasQuota,
  MtaasRun,
  MtaasRunState,
  MtaasService,
  MtaasTargetHealth,
  sessionProjectId,
  usedGpusFor,
} from '../mtaas-tab/mtaas.service';

/** Auto-refresh period for the live status of the selected target. */
const REFRESH_MS = 20000;
/** Runs of the selected runtime loaded to name running and queued runs. Counts come from per-state totals, not this sample. */
const RUN_SAMPLE_SIZE = 100;

const FINISHED_STATES: MtaasRunState[] = ['SUCCEEDED', 'NEEDS_REVIEW', 'FAILED', 'CANCELLED'];

const STATE_ORDER: MtaasRunState[] = [
  'RUNNING',
  'ADMITTED',
  'QUEUED',
  'EVALUATING',
  'RETRYING',
  'NEEDS_REVIEW',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
];

/** Result of one API call; a failed call shows its own message and does not blank the other cards. */
interface Safe<T> {
  value: T | null;
  error: string | null;
}

/** Cluster info and live connectivity for one K8S runtime (compute target), read in the same refresh. */
interface RuntimeSnapshot extends Safe<MtaasClusterInfo> {
  targetId: number;
  health: Safe<MtaasTargetHealth>;
}

/** Run count per state on the selected target, from state-filtered totals. */
type StateCounts = Partial<Record<MtaasRunState, number>>;

interface Snapshot {
  targetId: number;
  runtimes: RuntimeSnapshot[];
  quota: Safe<MtaasQuota>;
  queue: Safe<MtaasQueueEntry[]>;
  runs: Safe<{ content: MtaasRun[]; totalElements: number }>;
  stateCounts: Safe<StateCounts>;
}

/** Filter for the cluster picker: connection status or what the cluster offers. */
export type TargetFilter = 'all' | 'connected' | 'cpu' | 'gpu' | 'vram';


/** Connectivity of a runtime: the admin-free health probe, plus whether its cluster info could be read. */
export type RuntimeLink = 'ok' | 'bad' | 'off' | 'unknown';

/** One K8S runtime card, derived from its cluster info and health. */
export interface RuntimeCard {
  target: MtaasComputeTarget;
  info: MtaasClusterInfo | null;
  error: string | null;
  link: RuntimeLink;
  linkLabel: string;
  linkClass: string;
  /** Why the runtime is unreachable, from the health probe or the cluster-info call. */
  linkReason: string | null;
  checkedAt: string | null;
  cpuRequested: number;
  memoryRequestedGi: number;
  gpusFree: number;
  gpusTotal: number;
  hasCpu: boolean;
  hasGpu: boolean;
  hasVram: boolean;
  kindLabel: string;
}

/** What a runtime offers, read from its cluster info: CPU nodes, GPU nodes, or both. */
export function capabilityOf(info: MtaasClusterInfo | null | undefined): { cpu: boolean; gpu: boolean } {
  return { cpu: (info?.totalCpu ?? 0) > 0, gpu: (info?.totalGpus ?? 0) > 0 };
}

/** Connected only when the health probe says so; a failed cluster-info call or a failed probe means unreachable. */
export function runtimeLinkOf(available: boolean, clusterError: string | null, health: MtaasTargetHealth | null): RuntimeLink {
  if (!available) {
    return 'off';
  }
  if (clusterError || health?.ok === false) {
    return 'bad';
  }
  return health?.ok === true ? 'ok' : 'unknown';
}

export function runtimeLinkLabel(link: RuntimeLink): string {
  switch (link) {
    case 'ok':
      return 'Connected';
    case 'bad':
      return 'Unreachable';
    case 'off':
      return 'Disabled';
    default:
      return 'Checking…';
  }
}

export function capabilityLabel(cap: { cpu: boolean; gpu: boolean }): string {
  if (cap.cpu && cap.gpu) {
    return 'CPU + GPU';
  }
  if (cap.gpu) {
    return 'GPU';
  }
  return cap.cpu ? 'CPU' : 'No compute reported';
}

/** A queued run, named when the run is in the loaded sample. */
export interface QueuedRunView {
  runId: string;
  name: string;
  gpus: number;
  position: number | null;
  mine: boolean;
}

function safe<T>(source$: Observable<T>): Observable<Safe<T>> {
  return source$.pipe(
    map((value) => ({ value, error: null as string | null })),
    catchError((err: unknown) => of({ value: null as T | null, error: mapProblemDetails(err).detail }))
  );
}

/** True when the cluster reports GPU VRAM for at least one pool or node. */
function hasVramData(info: MtaasClusterInfo | null): boolean {
  return (info?.pools ?? []).some((p) => p.gpuVramGi != null)
    || (info?.nodes ?? []).some((n) => n.gpuVramGi != null);
}

function sumNodeField(info: MtaasClusterInfo | null, pick: (n: MtaasClusterNode) => number): number {
  return (info?.nodes ?? []).reduce((sum, n) => sum + (pick(n) || 0), 0);
}

/** Converts a Kubernetes CPU quantity ("500m", "2") to cores. */
function parseCpu(value: string | undefined): number {
  const n = parseFloat(value ?? '');
  if (isNaN(n)) {
    return 0;
  }
  return (value ?? '').trim().endsWith('m') ? n / 1000 : n;
}

/** Converts a memory quantity ("512Mi", "16Gi", "2G") to GiB. */
function parseMemoryGi(value: string | undefined): number {
  const match = /^([\d.]+)\s*([KMGT]i?)?$/i.exec((value ?? '').trim());
  if (!match) {
    return 0;
  }
  const unit = (match[2] ?? '').toUpperCase().replace('I', '');
  const toGi: Record<string, number> = { '': 1 / 1024 ** 3, K: 1 / 1024 ** 2, M: 1 / 1024, G: 1, T: 1024 };
  return parseFloat(match[1]) * (toGi[unit] ?? 0);
}

@Component({
  selector: 'app-mtaas-dashboard',
  templateUrl: './mtaas-dashboard.component.html',
  styleUrls: ['./mtaas-dashboard.component.scss'],
  standalone: false,
})
export class MtaasDashboardComponent implements OnInit, OnDestroy {
  projectId: number | null = sessionProjectId();

  targets: MtaasComputeTarget[] = [];
  targetsError: string | null = null;
  selectedTargetId: number | null = null;
  /** Cluster picker filter: name search and status / capability filter. The selected cluster is always listed. */
  targetFilter: TargetFilter = 'all';

  info: MtaasClusterInfo | null = null;
  infoError: string | null = null;
  quota: MtaasQuota | null = null;
  quotaError: string | null = null;
  queue: MtaasQueueEntry[] = [];
  queueError: string | null = null;
  /** Runs of the selected runtime, for names only. */
  runs: MtaasRun[] = [];
  /** All runs on the selected runtime, from the API's totalElements. */
  runTotal = 0;
  runsError: string | null = null;
  /** Run counts per state on the selected runtime, from state-filtered totals. */
  stateCounts: StateCounts = {};
  stateCountsError: string | null = null;

  /** Emits the time each snapshot was applied, so the page header can show the same refresh time. */
  @Output() refreshed = new EventEmitter<Date>();

  lastUpdated: Date | null = null;
  refreshing = false;

  /** Cluster info for every runtime (compute target), used by the runtime and connectivity panels. */
  runtimes: RuntimeSnapshot[] = [];

  /** Expand/collapse state per panel. */
  open: Record<string, boolean> = {
    runtimes: true,
    connectivity: true,
    resources: true,
    queue: true,
    queued: true,
    running: true,
    quota: true,
    runs: true,
    notice: true,
    pools: true,
    nodes: true,
    config: true,
  };

  private emptyPanelsHandled = false;
  private reload$ = new Subject<void>();
  private destroy$ = new Subject<void>();

  constructor(private service: MtaasService, private cdr: ChangeDetectorRef) {}

  ngOnInit(): void {
    this.reload$
      .pipe(
        tap(() => (this.refreshing = true)),
        switchMap(() => this.loadSnapshot()),
        takeUntil(this.destroy$)
      )
      .subscribe((snapshot) => this.applySnapshot(snapshot));

    this.service
      .getComputeTargets()
      .pipe(takeUntil(this.destroy$))
      .subscribe({
        next: (targets) => {
          this.targets = targets;
          this.targetsError = null;
          if (this.selectedTargetId == null) {
            this.selectedTargetId = (targets.find((t) => t.available) ?? targets[0])?.id ?? null;
          }
          this.reload();
        },
        error: (err: unknown) => {
          this.targets = [];
          this.targetsError = `Compute targets could not be loaded: ${mapProblemDetails(err).detail}`;
          this.cdr.markForCheck();
        },
      });

    timer(REFRESH_MS, REFRESH_MS)
      .pipe(takeUntil(this.destroy$))
      .subscribe(() => this.reload());
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }

  reload(): void {
    this.reload$.next();
  }

  toggle(key: string): void {
    this.open[key] = !this.open[key];
  }

  selectTarget(id: number): void {
    if (this.selectedTargetId === id) {
      return;
    }
    this.selectedTargetId = id;
    this.reload();
  }

  get selectedTarget(): MtaasComputeTarget | undefined {
    return this.targets.find((t) => t.id === this.selectedTargetId);
  }

  /** Clusters offered in the cluster dropdown for the selected type filter. */
  get filteredTargets(): MtaasComputeTarget[] {
    const cards = new Map(this.runtimeCards.map((rc) => [rc.target.id, rc] as const));
    return this.targets.filter((t) => {
      const card = cards.get(t.id);
      return (
        this.targetFilter === 'all' ||
        (this.targetFilter === 'connected' && card?.link === 'ok') ||
        (this.targetFilter === 'cpu' && !!card?.hasCpu) ||
        (this.targetFilter === 'gpu' && !!card?.hasGpu) ||
        (this.targetFilter === 'vram' && !!card?.hasVram)
      );
    });
  }

  /** Changing the type filter switches the dashboard to the first matching cluster when the current one no longer matches. */
  setTargetFilter(filter: TargetFilter): void {
    this.targetFilter = filter;
    const visible = this.filteredTargets;
    if (visible.length && !visible.some((t) => t.id === this.selectedTargetId)) {
      this.selectTarget(visible[0].id);
    }
  }

  readonly targetFilters: { value: TargetFilter; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'connected', label: 'Connected' },
    { value: 'cpu', label: 'CPU' },
    { value: 'gpu', label: 'GPU' },
    { value: 'vram', label: 'GPU VRAM' },
  ];

  /** Which custom dropdown is open ('type' | 'cluster'), or null when both are closed. */
  openMenu: 'type' | 'cluster' | null = null;

  toggleMenu(menu: 'type' | 'cluster'): void {
    this.openMenu = this.openMenu === menu ? null : menu;
  }

  pickType(value: TargetFilter): void {
    this.openMenu = null;
    this.setTargetFilter(value);
  }

  pickCluster(id: number): void {
    this.openMenu = null;
    this.selectTarget(id);
  }

  get selectedTypeLabel(): string {
    return this.targetFilters.find((f) => f.value === this.targetFilter)?.label ?? 'All';
  }

  get selectedClusterLabel(): string {
    const t = this.targets.find((x) => x.id === this.selectedTargetId);
    return t ? `${t.name} · ${this.kindOf(t.id)}${t.available ? '' : ' (offline)'}` : 'No cluster';
  }

  @HostListener('document:click')
  onDocumentClick(): void {
    this.openMenu = null;
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    this.openMenu = null;
  }

  // ── Derived capacity figures ───────────────────────────────────────────────

  /** CPU and memory requested by pods on the nodes (scheduled reservation, not live usage). */
  get cpuRequested(): number {
    return this.sumNodes((n) => n.cpuRequested);
  }

  get memoryRequestedGi(): number {
    return this.sumNodes((n) => n.memoryRequestedGi);
  }

  /** Whether the selected runtime has CPU and/or GPU nodes. Before info loads, both are shown. */
  get showCpu(): boolean {
    return this.info == null || capabilityOf(this.info).cpu;
  }

  get showGpu(): boolean {
    return this.info == null || capabilityOf(this.info).gpu;
  }

  /** Running load in the units this runtime actually has, e.g. "2.0 CPU · 1 GPU core". */
  get runningSummary(): string {
    const parts: string[] = [];
    if (this.showCpu) {
      parts.push(`${this.runningCpu.toFixed(1)} CPU`);
    }
    if (this.showGpu) {
      parts.push(`${this.runningGpus} GPU core${this.runningGpus === 1 ? '' : 's'}`);
    }
    return parts.join(' · ');
  }

  get cpuFree(): number {
    return Math.max(0, (this.info?.totalCpu ?? 0) - this.cpuRequested);
  }

  get memoryFreeGi(): number {
    return Math.max(0, (this.info?.totalMemoryGi ?? 0) - this.memoryRequestedGi);
  }

  get gpusUsed(): number {
    return Math.max(0, (this.info?.totalGpus ?? 0) - (this.info?.freeGpus ?? 0));
  }

  get projectGpusInUse(): number {
    return this.projectId == null ? 0 : usedGpusFor(this.queue, this.projectId);
  }

  get quotaRemaining(): number {
    return Math.max(0, (this.quota?.maxConcurrentGpus ?? 0) - this.projectGpusInUse);
  }

  private stateCount(state: MtaasRunState): number {
    return this.stateCounts[state] ?? 0;
  }

  /** Runs queued on the selected runtime, from the state total. */
  get queuedOnTarget(): number {
    return this.stateCount('QUEUED');
  }

  /** Runs holding GPUs on the selected runtime (admitted, running, or evaluating), from the state totals. Matches the backend GPU-holding states. */
  get runningOnTarget(): number {
    return this.stateCount('RUNNING') + this.stateCount('ADMITTED') + this.stateCount('EVALUATING');
  }

  /** Runs that finished on the selected runtime (succeeded, needs review, failed, cancelled), from the state totals. */
  get executedTotal(): number {
    return FINISHED_STATES.reduce((sum, s) => sum + this.stateCount(s), 0);
  }

  get myQueuedRuns(): number {
    return this.queue.filter((e) => e.projectId === this.projectId && e.state === 'QUEUED').length;
  }

  get stateBreakdown(): { state: MtaasRunState; count: number }[] {
    return STATE_ORDER.filter((s) => this.stateCount(s) > 0).map((state) => ({ state, count: this.stateCount(state) }));
  }

  get activeRuns(): number {
    return this.stateCount('RUNNING') + this.stateCount('ADMITTED') + this.stateCount('RETRYING');
  }

  /** Runtimes whose link is up (health probe ok). */
  get connectedCount(): number {
    return this.runtimeCards.filter((rc) => rc.link === 'ok').length;
  }

  get health(): 'ok' | 'warn' | 'bad' | 'unknown' {
    if (this.infoError) {
      return 'bad';
    }
    if (!this.info) {
      return 'unknown';
    }
    if (this.info.nodeCount > 0 && this.info.readyNodes === this.info.nodeCount) {
      return 'ok';
    }
    return this.info.readyNodes > 0 ? 'warn' : 'bad';
  }

  get healthLabel(): string {
    switch (this.health) {
      case 'ok':
        return 'Healthy';
      case 'warn':
        return 'Degraded';
      case 'bad':
        return 'Unreachable';
      default:
        return 'Loading';
    }
  }

  get instanceTypes(): string[] {
    const types = (this.info?.pools ?? []).map((p) => p.instanceType).filter((t): t is string => !!t);
    return [...new Set(types)];
  }

  pct(used: number, total: number): number {
    return total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0;
  }

  /** One card per K8S runtime (compute target), so AKS1, AKS2 and AKS3 are all visible at once. */
  get runtimeCards(): RuntimeCard[] {
    return this.targets.map((target) => {
      const snap = this.runtimes.find((r) => r.targetId === target.id);
      const info = snap?.value ?? null;
      const cap = capabilityOf(info);
      const error = snap?.error ?? null;
      const health = snap?.health.value ?? null;
      const link = runtimeLinkOf(target.available !== false, error, health);
      return {
        target,
        info,
        error,
        link,
        linkLabel: runtimeLinkLabel(link),
        linkClass: link === 'ok' ? 'conn--ok' : link === 'bad' ? 'conn--bad' : 'conn--off',
        linkReason: link === 'bad' ? health?.reason ?? error ?? snap?.health.error ?? null : null,
        checkedAt: health?.checkedAt ?? null,
        cpuRequested: sumNodeField(info, (n) => n.cpuRequested),
        memoryRequestedGi: sumNodeField(info, (n) => n.memoryRequestedGi),
        gpusFree: info?.freeGpus ?? 0,
        gpusTotal: info?.totalGpus ?? 0,
        hasCpu: cap.cpu,
        hasGpu: cap.gpu,
        hasVram: hasVramData(info),
        kindLabel: capabilityLabel(cap),
      };
    });
  }

  /** Capability label for a runtime chip, read from its cluster info once loaded. */
  kindOf(targetId: number): string {
    return this.runtimeCards.find((rc) => rc.target.id === targetId)?.kindLabel ?? 'Checking…';
  }

  /** Queued entries on the selected target, named from the runs sample, earliest position first. */
  get queuedRuns(): QueuedRunView[] {
    const runsById = new Map(this.runs.map((r) => [r.runId, r] as const));
    return this.queue
      .filter((e) => e.state === 'QUEUED')
      .map((e) => {
        const run = runsById.get(e.runId);
        const mine = e.projectId != null && e.projectId === this.projectId;
        return {
          runId: e.runId,
          name: run?.displayName || run?.templateName || (mine ? `Run ${e.runId.slice(0, 8)}` : 'Other project run'),
          gpus: e.gpus,
          position: e.queuePosition ?? null,
          mine,
        };
      })
      .sort((a, b) => (a.position ?? Number.MAX_SAFE_INTEGER) - (b.position ?? Number.MAX_SAFE_INTEGER));
  }

  /** Queued runs whose names are known (the caller's own project). Other projects' runs are not named by the API. */
  get queuedMine(): QueuedRunView[] {
    return this.queuedRuns.filter((q) => q.mine);
  }

  /** Queued runs not named in the queue list (other projects). Same total as the Queued count. */
  get queuedOtherCount(): number {
    return Math.max(0, this.queuedOnTarget - this.queuedMine.length);
  }

  /** Runs holding resources now (admitted or running) in the loaded sample. */
  get runningRuns(): MtaasRun[] {
    return this.runs.filter((r) => r.state === 'RUNNING' || r.state === 'ADMITTED');
  }

  /** GPU cores held on the selected runtime, from the queue (exact for every run, not only the sample). */
  get runningGpus(): number {
    return this.queue
      .filter((e) => e.state === 'ADMITTED' || e.state === 'RUNNING')
      .reduce((sum, e) => sum + (e.gpus || 0), 0);
  }

  get runningCpu(): number {
    return this.runningRuns.reduce((sum, r) => sum + parseCpu(r.cpu), 0);
  }

  get runningMemoryGi(): number {
    return this.runningRuns.reduce((sum, r) => sum + parseMemoryGi(r.memory), 0);
  }

  // ── Loading ────────────────────────────────────────────────────────────────

  private loadSnapshot(): Observable<Snapshot | null> {
    const targetId = this.selectedTargetId;
    if (targetId == null) {
      return of(null);
    }
    this.projectId = sessionProjectId();
    const projectId = this.projectId;
    const noQuota = of<Safe<MtaasQuota>>({ value: null, error: null });
    const runtimeCalls = this.targets.map((t) =>
      forkJoin({
        cluster: safe(this.service.getClusterInfo(t.id)),
        health: safe(this.service.getTargetHealth(t.id)),
      }).pipe(
        map(({ cluster, health }) => ({ targetId: t.id, ...cluster, health }))
      )
    );
    return forkJoin({
      runtimes: runtimeCalls.length ? forkJoin(runtimeCalls) : of<RuntimeSnapshot[]>([]),
      quota:
        projectId == null
          ? noQuota
          : safe(this.service.getQuotas(projectId)).pipe(
              map((res) => ({
                value: res.value?.find((q) => q.computeTargetId === targetId) ?? null,
                error: res.error,
              }))
            ),
      queue: safe(this.service.getQueue(targetId)),
      runs: safe(this.service.getRuns({ state: '', templateId: null, targetId, page: 0, size: RUN_SAMPLE_SIZE })),
      stateCounts: safe(this.countRunsByState(targetId)),
    }).pipe(map((parts) => ({ targetId, ...parts })));
  }

  /** Total runs per state on the target. Size 1 because only totalElements is used. A failed state counts as 0 so the other tiles still load. */
  private countRunsByState(targetId: number): Observable<StateCounts> {
    return forkJoin(
      STATE_ORDER.map((state) =>
        this.service
          .getRuns({ state, templateId: null, targetId, page: 0, size: 1 })
          .pipe(
            map((page) => ({ state, count: page.totalElements })),
            catchError(() => of({ state, count: 0 }))
          )
      )
    ).pipe(
      map((totals) => totals.reduce<StateCounts>((counts, t) => ({ ...counts, [t.state]: t.count }), {}))
    );
  }

  private applySnapshot(snapshot: Snapshot | null): void {
    this.refreshing = false;
    if (snapshot && snapshot.targetId === this.selectedTargetId) {
      this.runtimes = snapshot.runtimes;
      const selected = snapshot.runtimes.find((r) => r.targetId === snapshot.targetId);
      this.info = selected?.value ?? null;
      this.infoError = selected?.error ?? null;
      this.quota = snapshot.quota.value;
      this.quotaError = snapshot.quota.error;
      this.queue = snapshot.queue.value ?? [];
      this.queueError = snapshot.queue.error;
      this.runs = snapshot.runs.value?.content ?? [];
      this.runTotal = snapshot.runs.value?.totalElements ?? 0;
      this.runsError = snapshot.runs.error;
      this.stateCounts = snapshot.stateCounts.value ?? {};
      this.stateCountsError = snapshot.stateCounts.error;
      this.lastUpdated = new Date();
      this.collapseEmptyPanels();
      this.refreshed.emit(this.lastUpdated);
    }
    this.cdr.markForCheck();
  }

  /** On the first load only, panels with nothing to show start collapsed; later toggles are the user's. */
  private collapseEmptyPanels(): void {
    if (this.emptyPanelsHandled) {
      return;
    }
    this.emptyPanelsHandled = true;
    const hasUsage = !!this.info?.usage &&
      (this.info.usage.cpuUsedCores != null || this.info.usage.memoryUsedGi != null || this.info.usage.gpuVramTotalGi != null);
    this.open.quota = !!this.quota;
    this.open.runs = this.runTotal > 0;
    this.open.queue = this.runningOnTarget > 0 || this.queuedOnTarget > 0 || this.projectGpusInUse > 0;
    this.open.notice = hasUsage;
  }

  private sumNodes(pick: (n: MtaasClusterNode) => number): number {
    return sumNodeField(this.info, pick);
  }
}
