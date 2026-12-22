import { ChangeDetectorRef, Component, OnDestroy, OnInit } from '@angular/core';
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
  queuedCount,
  sessionProjectId,
  usedGpusFor,
} from '../mtaas-tab/mtaas.service';

/** Auto-refresh period for the live status of the selected target. */
const REFRESH_MS = 20000;
/** Runs fetched for the state breakdown; the total comes from the API's totalElements. */
const RUN_SAMPLE_SIZE = 100;

const STATE_ORDER: MtaasRunState[] = [
  'RUNNING',
  'ADMITTED',
  'QUEUED',
  'RETRYING',
  'NEEDS_REVIEW',
  'PENDING',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
];

/** Result of one API call; a failed call shows its own message and does not blank the other cards. */
interface Safe<T> {
  value: T | null;
  error: string | null;
}

interface Snapshot {
  targetId: number;
  info: Safe<MtaasClusterInfo>;
  quota: Safe<MtaasQuota>;
  queue: Safe<MtaasQueueEntry[]>;
  runs: Safe<{ content: MtaasRun[]; totalElements: number }>;
}

function safe<T>(source$: Observable<T>): Observable<Safe<T>> {
  return source$.pipe(
    map((value) => ({ value, error: null as string | null })),
    catchError((err: unknown) => of({ value: null as T | null, error: mapProblemDetails(err).detail }))
  );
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

  info: MtaasClusterInfo | null = null;
  infoError: string | null = null;
  quota: MtaasQuota | null = null;
  quotaError: string | null = null;
  queue: MtaasQueueEntry[] = [];
  queueError: string | null = null;
  runs: MtaasRun[] = [];
  runTotal = 0;
  runsError: string | null = null;

  lastUpdated: Date | null = null;
  refreshing = false;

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

  // ── Derived capacity figures ───────────────────────────────────────────────

  /** CPU and memory requested by pods on the nodes (scheduled reservation, not live usage). */
  get cpuRequested(): number {
    return this.sumNodes((n) => n.cpuRequested);
  }

  get memoryRequestedGi(): number {
    return this.sumNodes((n) => n.memoryRequestedGi);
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

  get queuedOnTarget(): number {
    return queuedCount(this.queue);
  }

  get runningOnTarget(): number {
    return this.queue.filter((e) => e.state === 'ADMITTED' || e.state === 'RUNNING').length;
  }

  get myQueuedRuns(): number {
    return this.queue.filter((e) => e.projectId === this.projectId && e.state === 'QUEUED').length;
  }

  get stateBreakdown(): { state: MtaasRunState; count: number }[] {
    const counts = new Map<MtaasRunState, number>();
    for (const run of this.runs) {
      counts.set(run.state, (counts.get(run.state) ?? 0) + 1);
    }
    return STATE_ORDER.filter((s) => counts.has(s)).map((state) => ({ state, count: counts.get(state) ?? 0 }));
  }

  get activeRuns(): number {
    return this.runs.filter((r) => r.state === 'RUNNING' || r.state === 'ADMITTED' || r.state === 'RETRYING').length;
  }

  get runsSampled(): boolean {
    return this.runTotal > this.runs.length;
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

  // ── Loading ────────────────────────────────────────────────────────────────

  private loadSnapshot(): Observable<Snapshot | null> {
    const targetId = this.selectedTargetId;
    if (targetId == null) {
      return of(null);
    }
    this.projectId = sessionProjectId();
    const projectId = this.projectId;
    const noQuota = of<Safe<MtaasQuota>>({ value: null, error: null });
    return forkJoin({
      info: safe(this.service.getClusterInfo(targetId)),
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
      runs: safe(this.service.getRuns({ state: '', templateId: null, page: 0, size: RUN_SAMPLE_SIZE })),
    }).pipe(map((parts) => ({ targetId, ...parts })));
  }

  private applySnapshot(snapshot: Snapshot | null): void {
    this.refreshing = false;
    if (snapshot && snapshot.targetId === this.selectedTargetId) {
      this.info = snapshot.info.value;
      this.infoError = snapshot.info.error;
      this.quota = snapshot.quota.value;
      this.quotaError = snapshot.quota.error;
      this.queue = snapshot.queue.value ?? [];
      this.queueError = snapshot.queue.error;
      this.runs = snapshot.runs.value?.content ?? [];
      this.runTotal = snapshot.runs.value?.totalElements ?? 0;
      this.runsError = snapshot.runs.error;
      this.lastUpdated = new Date();
    }
    this.cdr.markForCheck();
  }

  private sumNodes(pick: (n: MtaasClusterNode) => number): number {
    return (this.info?.nodes ?? []).reduce((sum, n) => sum + (pick(n) || 0), 0);
  }
}
