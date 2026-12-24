import { Component, ElementRef, Input, NgZone, OnChanges, OnDestroy, SimpleChanges, ViewChild } from '@angular/core';
import { Observable, reduce, Subscription } from 'rxjs';
import { Services } from '../../legacy/services/service';
import { appendCapped, LineSplitter, LogClassifier, LogEntry } from './deployment-log.utils';
import { DeploymentMonitorService } from './deployment-monitor.service';
import {
  ApiErrorDto,
  CheckpointDto,
  DeploymentEventDto,
  DeploymentStatusDto,
  LogStreamStatus,
  MetricSeriesDto,
  OperationAcceptedDto,
} from './deployment-monitor.models';

const RECENT_EVENT_LIMIT = 6;
const POLL_INTERVAL_MS = 10000;
const LIVE_STATES = ['DEPLOYING', 'RUNNING', 'STOPPING'];
export const NO_RECORDS = 'No records available';

/** How many of the most recent lines are loaded when the stream (re)connects, before new lines follow. */
const LOG_TAIL = 500;
const LOG_DOWNLOAD_TAIL = 100000;
/** Lines that arrive within this window are rendered together, so a fast stream does not run change detection per chunk. */
const LOG_FLUSH_MS = 200;
/** Backoff while the run has no pod yet (404). */
const LOG_RETRY_DELAYS_MS = [2000, 5000, 10000];
const LOG_MAX_NO_POD_RETRIES = 60;
/** Pause before reconnecting a live run whose stream was closed by the server. */
const LOG_RECONNECT_MS = 1500;
const LOG_AT_BOTTOM_PX = 24;

@Component({
  selector: 'app-deployment-monitor',
  templateUrl: './deployment-monitor.component.html',
  styleUrls: ['./deployment-monitor.component.scss'],
  standalone: false,
})
export class DeploymentMonitorComponent implements OnChanges, OnDestroy {
  @Input() deploymentId = '';
  /** Training run UUID for the live log. Used only by the Logs panel; falls back to deploymentId when empty. */
  @Input() logRunId = '';
  /** True when the host pipeline reports a successful container deployment. */
  @Input() deployed = false;
  @ViewChild('logView') private logView?: ElementRef<HTMLElement>;

  readonly noRecords = NO_RECORDS;
  status: DeploymentStatusDto | null = null;
  metrics: MetricSeriesDto | null = null;
  checkpoints: CheckpointDto[] = [];
  checkpointsUnsupportedReason: string | null = null;
  recentEvents: DeploymentEventDto[] = [];
  selectedCheckpointId = '';
  loadError: ApiErrorDto | null = null;
  loading = false;
  busy = false;
  refreshing = false;

  logEntries: LogEntry[] = [];
  logStatus: LogStreamStatus = 'idle';
  logError: ApiErrorDto | null = null;
  /** Auto-scroll. Turned off when the user scrolls up, on again from "Jump to latest". */
  logFollow = true;
  logAtBottom = true;

  private lastVersion = -1;
  private lastSequence = 0;
  private fetching = false;
  private pollTimer: ReturnType<typeof setInterval> | null = null;

  private logSub: Subscription | null = null;
  /** Retry (no pod yet), reconnect (stream closed while live) or restart timer. */
  private logTimer: ReturnType<typeof setTimeout> | null = null;
  private logFlushTimer: ReturnType<typeof setTimeout> | null = null;
  private logPending: string[] = [];
  private logSplitter = new LineSplitter();
  /** Remembers whether the lines being read are inside a Python traceback, so every frame is marked as an error. */
  private logClassifier = new LogClassifier();
  private logSeq = 0;
  /** True from (re)connecting until the new stream delivers its first lines, which replace the lines on screen. */
  private logReplace = false;
  private logNoPodRetries = 0;
  /** Incremented on every stream start or stop so callbacks from an old stream are ignored. */
  private logGen = 0;

  constructor(
    private monitor: DeploymentMonitorService,
    private services: Services,
    private zone: NgZone,
  ) {}

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['deploymentId']) this.start();
    else if (changes['logRunId'] && this.hasId) this.restartLogStream();
  }

  ngOnDestroy(): void {
    this.stopPolling();
    this.stopLogStream();
  }

  /**
   * Keeps a live deployment fresh without the user pressing refresh. It also retries while there is no status yet
   * (the first call failed, e.g. the backend was restarting), so the monitor recovers on its own instead of staying empty.
   */
  private startPolling(): void {
    if (this.pollTimer) return;
    this.pollTimer = setInterval(() => {
      if (this.hasId && !this.busy && (!this.status || LIVE_STATES.includes(this.status.state))) this.fetchStatus();
    }, POLL_INTERVAL_MS);
  }

  private stopPolling(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
  }

  get hasId(): boolean {
    return !!this.deploymentId;
  }

  /** Why the monitor has no deployment id to query, shown to the user instead of a generic message. */
  get unavailableReason(): string {
    if (this.hasId) return '';
    return this.deployed
      ? 'The deployment is active, but the backend has not sent a deployment ID yet. ' +
        'The monitor APIs need that ID, so no request was made. Expected: pipeline_status includes "deploymentId".'
      : 'No active deployment. Use "Deploy as Container" to start a deployment and monitor it here.';
  }

  get idLabel(): string {
    if (this.hasId) return this.deploymentId;
    return this.deployed ? 'Active, waiting for deployment ID' : 'No active deployment';
  }

  get canStop(): boolean {
    return !this.busy && !!this.status?.allowedActions.includes('STOP');
  }

  get canResume(): boolean {
    return !this.busy && this.status?.allowedActions.includes('RESUME') && (!!this.selectedCheckpointId || this.checkpoints.length === 0);
  }

  get canRetryRegistration(): boolean {
    return !this.busy && this.status?.registration.state === 'FAILED';
  }

  get latestMetric(): number | null {
    const points = this.metrics?.points ?? [];
    return points.length ? points[points.length - 1].value : null;
  }

  get registrationView(): { icon: string; text: string; link: string | null } {
    const reg = this.status?.registration;
    switch (reg?.state) {
      case 'REGISTERED': return {
        icon: 'verified',
        text: reg.modelName || 'Model',
        link: reg.modelId ? `#/landing/data/models/preview/${encodeURIComponent(reg.modelId)}` : null,
      };
      case 'REGISTERING': return { icon: 'sync', text: 'Saving to Models...', link: null };
      case 'PENDING': return { icon: 'hourglass_top', text: 'Waiting to save to Models', link: null };
      case 'FAILED': return { icon: 'error', text: `Failed: ${reg.failureReason || 'unknown error'}`, link: null };
      default: return { icon: 'inbox', text: NO_RECORDS, link: null };
    }
  }

  /** Sparkline geometry in a 300x90 viewBox. */
  get chart(): { line: string; area: string } {
    const points = this.metrics?.points ?? [];
    if (points.length < 2) return { line: '', area: '' };
    const values = points.map(p => p.value);
    const min = Math.min(...values);
    const span = Math.max(...values) - min || 1;
    const W = 300, H = 90, PAD = 8;
    const coords = points.map((p, i) => ({
      x: PAD + (i * (W - 2 * PAD)) / (points.length - 1),
      y: PAD + (1 - (p.value - min) / span) * (H - 2 * PAD),
    }));
    const line = coords.map(c => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
    const first = coords[0];
    const last = coords[coords.length - 1];
    return { line, area: `${first.x.toFixed(1)},${H} ${line} ${last.x.toFixed(1)},${H}` };
  }

  refresh(): void {
    if (!this.hasId) {
      this.services.message(this.unavailableReason, 'error');
      return;
    }
    this.refreshing = true;
    this.services.message('Refreshing deployment status...', 'success');
    this.fetchStatus();
  }

  stop(): void {
    this.runAction(this.monitor.stop(this.deploymentId), 'Stop requested');
  }

  resume(): void {
    this.runAction(
      this.monitor.resume(this.deploymentId, this.selectedCheckpointId),
      `Resuming from ${this.selectedCheckpointId}`,
    );
  }

  retryRegistration(): void {
    this.runAction(this.monitor.retryRegistration(this.deploymentId), 'Retrying Models registration');
  }

  /** Loads the deployment once when the id is set. Further loads happen only on Refresh or an explicit action. */
  private start(): void {
    this.clearData();
    this.loadError = null;
    this.lastVersion = -1;
    this.lastSequence = 0;
    this.stopPolling();
    this.stopLogStream();
    this.logEntries = [];
    this.logError = null;
    this.logStatus = 'idle';
    if (!this.hasId) return;
    this.startPolling();

    this.loading = true;
    this.fetchStatus();
    // Do not wait for the status call: show the latest log lines right away. Once the status says the deployment is
    // live, applyStatus switches to a followed stream.
    this.syncLogStream();
  }

  private fetchStatus(): void {
    const id = this.deploymentId;
    if (!id || this.fetching) return;
    this.fetching = true;
    this.monitor.getStatus(id).subscribe({
      next: s => {
        this.fetching = false;
        this.refreshing = false;
        if (id === this.deploymentId) this.applyStatus(s);
      },
      error: (e: ApiErrorDto) => {
        this.fetching = false;
        this.refreshing = false;
        if (id === this.deploymentId) this.onLoadError(e);
      },
    });
  }

  private applyStatus(s: DeploymentStatusDto): void {
    this.loading = false;
    this.loadError = null;
    this.status = s;
    if (s.version !== this.lastVersion) {
      this.lastVersion = s.version;
      this.loadSeriesAndCheckpoints();
    }
    this.fetchEvents();
    this.syncLogStream();
  }

  private onLoadError(e: ApiErrorDto): void {
    this.loading = false;
    this.loadError = e;
    this.clearData();
  }

  private clearData(): void {
    this.status = null;
    this.metrics = null;
    this.checkpoints = [];
    this.checkpointsUnsupportedReason = null;
    this.recentEvents = [];
    this.selectedCheckpointId = '';
  }

  private loadSeriesAndCheckpoints(): void {
    const id = this.deploymentId;
    this.monitor.getMetrics(id, 'loss').subscribe({
      next: m => { if (id === this.deploymentId) this.metrics = m; },
      error: () => { if (id === this.deploymentId) this.metrics = null; },
    });
    this.monitor.getCheckpoints(id).subscribe({
      next: res => {
        if (id !== this.deploymentId) return;
        this.checkpoints = res.checkpoints;
        this.checkpointsUnsupportedReason = res.unsupportedReason ?? null;
        const selectionValid = this.checkpoints.some(c => c.checkpointId === this.selectedCheckpointId && c.valid);
        if (!selectionValid) {
          this.selectedCheckpointId = this.checkpoints.find(c => c.valid)?.checkpointId ?? '';
        }
      },
      error: () => {
        if (id !== this.deploymentId) return;
        this.checkpoints = [];
        this.selectedCheckpointId = '';
      },
    });
  }

  private fetchEvents(): void {
    const id = this.deploymentId;
    this.monitor.getEvents(id, this.lastSequence).subscribe({
      next: res => {
        if (id !== this.deploymentId || res.events.length === 0) return;
        this.lastSequence = res.latestSequence;
        this.recentEvents = [...res.events.reverse(), ...this.recentEvents].slice(0, RECENT_EVENT_LIMIT);
      },
      error: () => { /* activity list is best-effort; status errors are shown by fetchStatus */ },
    });
  }

  get isLive(): boolean {
    return !!this.status && LIVE_STATES.includes(this.status.state);
  }

  get logText(): string {
    return this.logEntries.map(e => e.text).join('\n');
  }

  trackLogLine(_index: number, line: LogEntry): number {
    return line.n;
  }

  /** Name of the pipeline step that is running now; shown as the log's source in the panel header. */
  get logStepLabel(): string {
    return this.status?.steps.find(s => s.state === 'RUNNING')?.name ?? '';
  }

  get logChipLabel(): string {
    switch (this.logStatus) {
      case 'live': return 'Live';
      case 'waiting': return 'Waiting';
      case 'ended': return 'Ended';
      case 'error': return 'Error';
      default: return 'Idle';
    }
  }

  retryLogs(): void {
    this.logNoPodRetries = 0;
    this.startLogStream();
  }

  clearLogs(): void {
    this.logEntries = [];
    this.logPending = [];
  }

  toggleLogFollow(): void {
    this.logFollow = !this.logFollow;
    if (this.logFollow) this.scrollLogsIfFollowing();
  }

  /** Turns auto-scroll off when the user scrolls away from the bottom. */
  onLogScroll(el: HTMLElement): void {
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < LOG_AT_BOTTOM_PX;
    if (!atBottom && this.logFollow) this.logFollow = false;
  }

  copyLogs(): void {
    navigator.clipboard.writeText(this.logText).then(
      () => this.services.message('Logs copied', 'success'),
      () => this.services.message('Could not copy logs', 'error'),
    );
  }

  /** Downloads the full log (up to the backend limit) instead of only the lines in the viewer. */
  downloadLogs(): void {
    const id = this.deploymentId;
    this.monitor
      .streamLogs(id, { attempt: null, tail: LOG_DOWNLOAD_TAIL, follow: false })
      .pipe(reduce((text, chunk) => text + chunk, ''))
      .subscribe({
        next: text => this.saveTextFile(text, `${id}-logs.txt`),
        error: (e: ApiErrorDto) => this.services.message(e.detail, 'error'),
      });
  }

  private saveTextFile(text: string, name: string): void {
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url));
  }

  /**
   * Streams the run's log while the deployment is live. A finished run gets one request without follow, so the
   * panel shows its last lines. A closed stream on a live run is reconnected with a fresh tail, which replaces the buffer.
   */
  private syncLogStream(): void {
    if (!this.hasId || this.logSub || this.logTimer) return;
    if (this.isLive) {
      if (this.logStatus === 'idle') this.startLogStream();
      else if (this.logStatus === 'ended') this.scheduleLogStart(LOG_RECONNECT_MS);
    } else if (this.logStatus === 'idle') {
      this.startLogStream();
    }
  }

  private restartLogStream(): void {
    if (!this.hasId) return;
    this.logNoPodRetries = 0;
    this.startLogStream();
  }

  private startLogStream(): void {
    const id = this.logRunId || this.deploymentId;
    this.stopLogStream();
    if (!id) return;
    const gen = this.logGen;
    const follow = this.isLive;
    // Keep the lines already on screen while (re)connecting; the new stream's first lines replace them. Otherwise
    // every reconnect (redeploy, idle end, early read then live read) would blank the panel and show "Waiting".
    this.logReplace = true;
    this.logError = null;
    this.logStatus = 'waiting';

    // Chunks arrive outside Angular; only the batched flush and the terminal callbacks re-enter the zone.
    this.zone.runOutsideAngular(() => {
      this.logSub = this.monitor
        .streamLogs(id, { attempt: null, tail: LOG_TAIL, follow })
        .subscribe({
          next: chunk => { if (gen === this.logGen) this.onLogChunk(chunk); },
          error: (e: ApiErrorDto) => this.zone.run(() => { if (gen === this.logGen) this.onLogError(e); }),
          complete: () => this.zone.run(() => { if (gen === this.logGen) this.onLogComplete(); }),
        });
    });
  }

  private stopLogStream(): void {
    this.logGen++;
    this.logSub?.unsubscribe();
    this.logSub = null;
    if (this.logTimer) clearTimeout(this.logTimer);
    this.logTimer = null;
    if (this.logFlushTimer) clearTimeout(this.logFlushTimer);
    this.logFlushTimer = null;
    this.logPending = [];
    this.logSplitter = new LineSplitter();
    this.logClassifier = new LogClassifier();
  }

  private scheduleLogStart(delayMs: number): void {
    if (this.logTimer) clearTimeout(this.logTimer);
    this.logTimer = setTimeout(() => {
      this.logTimer = null;
      this.startLogStream();
    }, delayMs);
  }

  private onLogChunk(chunk: string): void {
    this.logPending.push(...this.logSplitter.push(chunk));
    this.logNoPodRetries = 0;
    if (!this.logFlushTimer) {
      this.logFlushTimer = setTimeout(() => {
        this.logFlushTimer = null;
        this.zone.run(() => this.flushLogs());
      }, LOG_FLUSH_MS);
    }
  }

  private flushLogs(): void {
    if (this.logPending.length === 0) return;
    if (this.logReplace) {
      // first lines of a new connection: they carry the tail again, so they replace what was shown before
      this.logEntries = [];
      this.logSeq = 0;
      this.logReplace = false;
    }
    const entries = this.logPending.map(text => ({ n: ++this.logSeq, text, level: this.logClassifier.classify(text) }));
    this.logPending = [];
    this.logEntries = appendCapped(this.logEntries, entries);
    if (this.logStatus === 'waiting') this.logStatus = 'live';
    this.scrollLogsIfFollowing();
  }

  private onLogError(e: ApiErrorDto): void {
    this.logSub = null;
    // 404 without LOGS_UNAVAILABLE means the pod does not exist yet. Keep polling while the run is live.
    const noPodYet = e.status === 404 && e.code !== 'LOGS_UNAVAILABLE';
    // Also while the status is still unknown: the log read now starts before the status call returns.
    if (noPodYet && (this.isLive || !this.status) && this.logNoPodRetries < LOG_MAX_NO_POD_RETRIES) {
      const delay = LOG_RETRY_DELAYS_MS[Math.min(this.logNoPodRetries, LOG_RETRY_DELAYS_MS.length - 1)];
      this.logNoPodRetries++;
      this.logStatus = 'waiting';
      this.scheduleLogStart(delay);
      return;
    }
    this.logStatus = 'error';
    this.logError = e;
  }

  private onLogComplete(): void {
    this.logSub = null;
    this.logPending.push(...this.logSplitter.end());
    this.flushLogs();
    this.logStatus = 'ended';
    // Re-read the status: if the run is still live, applyStatus reconnects.
    this.fetchStatus();
  }

  private scrollLogsIfFollowing(): void {
    if (!this.logFollow) return;
    // Runs after change detection has rendered the new lines.
    setTimeout(() => {
      const el = this.logView?.nativeElement;
      if (el) el.scrollTop = el.scrollHeight;
    });
  }

  private runAction(op: Observable<OperationAcceptedDto>, successMessage: string): void {
    this.busy = true;
    op.subscribe({
      next: () => {
        this.busy = false;
        this.services.message(successMessage, 'success');
        this.fetchStatus();
      },
      error: (e: ApiErrorDto) => {
        this.busy = false;
        this.services.message(e.detail, 'error');
      },
    });
  }
}
