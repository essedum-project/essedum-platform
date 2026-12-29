import { Location } from '@angular/common';
import { ChangeDetectorRef, Component, Input, OnChanges, OnDestroy, OnInit, SimpleChanges } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { ActivatedRoute, Router } from '@angular/router';
import { Subject, Subscription } from 'rxjs';
import { Services } from '@essedum/shared-lib';
import { finalize, takeUntil } from 'rxjs/operators';
import { AipGridAction, AipGridColumn } from '../../sharedModule/aip-grid/aip-grid.component';
import {
  MTAAS_RUN_STATES,
  MtaasRun,
  MtaasRunState,
  MtaasService,
  MtaasTemplate,
  isActiveRunState,
  isStoppable,
  mapProblemDetails,
} from './mtaas.service';
import { MtaasStopConfirmComponent } from './mtaas-stop-confirm/mtaas-stop-confirm.component';
import { MtaasWizardComponent, MtaasWizardData } from './mtaas-wizard/mtaas-wizard.component';
import { MtaasRunDetailComponent } from './mtaas-run-detail/mtaas-run-detail.component';
import { MtaasTemplateDetailComponent } from './mtaas-template-detail/mtaas-template-detail.component';

/** Flattened row the shared aip-grid renders; `run` keeps the original for actions. */
export interface MtaasRunRow {
  runId: string;
  displayName: string;
  templateLabel: string;
  datasetLabel: string;
  resourceLabel: string;
  state: MtaasRunState;
  queuePosition?: number;
  createdAt: string;
  run: MtaasRun;
}

@Component({
  selector: 'app-mtaas-tab',
  templateUrl: './mtaas-tab.component.html',
  styleUrls: ['./mtaas-tab.component.scss'],
  standalone: false,
})
export class MtaasTabComponent implements OnInit, OnChanges, OnDestroy {
  @Input() search = '';

  readonly states = MTAAS_RUN_STATES;
  readonly pageSize = 10;

  // ── Shared aip-grid configuration (same design as the Skills table) ──────
  readonly GRID_TEMPLATE = '22% 16% 14% 18% 12% 12% 6%';
  readonly gridColumns: AipGridColumn[] = [
    { key: 'name', label: 'Run', field: 'displayName', cssClass: 'col-mt-name', type: 'icon-text', icon: 'model_training', subField: 'runId' },
    { key: 'template', label: 'Template', field: 'templateLabel', cssClass: 'col-mt-template', type: 'text', textCssClass: 'mtaas-text' },
    { key: 'dataset', label: 'Dataset', field: 'datasetLabel', cssClass: 'col-mt-dataset', type: 'text', textCssClass: 'mtaas-text' },
    { key: 'resources', label: 'Resources', field: 'resourceLabel', cssClass: 'col-mt-resources', type: 'text', textCssClass: 'mtaas-text' },
    {
      key: 'status', label: 'Status', field: 'state', cssClass: 'col-mt-status', type: 'badge',
      badgeCssFn: (v) => `mtaas-state-badge state-${String(v || 'pending').toLowerCase()}`,
      badgeLabelFn: (v, row: MtaasRunRow) => this.stateLabel(v, row?.queuePosition),
    },
    {
      key: 'created', label: 'Created', field: 'createdAt', cssClass: 'col-mt-created', type: 'date', textCssClass: 'mtaas-date',
      dateFn: (v) => this.formatDate(v),
    },
  ];
  readonly gridActions: AipGridAction[] = [
    { key: 'view', label: 'View run', icon: 'visibility', iconCssClass: 'mtaas-icon-view' },
    { key: 'clone', label: 'Clone as new run', icon: 'content_copy', iconCssClass: 'mtaas-icon-clone' },
    // Only for runs that are not finished; the server rejects a stop on a terminal run.
    {
      key: 'stop', label: 'Stop run', icon: 'stop_circle', iconCssClass: 'mtaas-icon-stop',
      visibleFn: (row: MtaasRunRow) => isStoppable(row.state),
    },
  ];

  view: 'runs' | 'templates' = 'runs';
  runs: MtaasRun[] = [];
  gridRows: MtaasRunRow[] = [];
  stateFilter: MtaasRunState | '' = '';
  templateFilter: number | '' = '';
  templates: MtaasTemplate[] = [];
  filterExpanded = false;
  loading = false;
  error = false;
  page = 0;
  totalPages = 0;
  totalElements = 0;
  // Pagination inputs for aip-grid's pager; kept as fields so they are not rebuilt every change detection.
  pageArr: number[] = [];
  hoverStates: boolean[] = [];

  private destroy$ = new Subject<void>();
  /** Runs with a stop request in flight, so a double click cannot send two. */
  private stopping = new Set<string>();
  /** While a listed run is still progressing, the list re-fetches silently so state changes show without a manual refresh. */
  private static readonly POLL_MS = 5000;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private loadSub: Subscription | null = null;

  constructor(
    private service: MtaasService,
    private services: Services,
    private dialog: MatDialog,
    private cdr: ChangeDetectorRef,
    private router: Router,
    private route: ActivatedRoute,
    private location: Location
  ) {}

  ngOnInit(): void {
    this.restoreFromUrl();
    this.load();
    this.service
      .getTemplates()
      .pipe(takeUntil(this.destroy$))
      .subscribe({
        next: (templates) => {
          this.templates = templates;
          this.cdr.markForCheck();
        },
        error: () => {
          // Template filter stays empty ("All" only); runs still load.
          this.templates = [];
        },
      });
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['search']) {
      this.rebuildRows();
    }
  }

  ngOnDestroy(): void {
    this.clearPoll();
    this.destroy$.next();
    this.destroy$.complete();
  }

  get hasActiveFilters(): boolean {
    return !!this.stateFilter || this.templateFilter !== '';
  }

  get activeFiltersSummary(): string {
    const parts: string[] = [];
    if (this.stateFilter) {
      parts.push(this.stateFilter.charAt(0) + this.stateFilter.slice(1).toLowerCase());
    }
    if (this.templateFilter !== '') {
      parts.push(this.templateNameFor(this.templateFilter));
    }
    return parts.join(' · ');
  }

  templateNameFor(id: number | ''): string {
    return this.templates.find((t) => t.id === id)?.name ?? `Template ${id}`;
  }

  onStateChange(value: MtaasRunState | ''): void {
    this.stateFilter = value;
    this.reload();
  }

  onTemplateChange(value: number | ''): void {
    this.templateFilter = value;
    this.reload();
  }

  onGridAction(event: { key: string; row: MtaasRunRow }): void {
    if (event.key === 'view') {
      this.viewRun(event.row.run);
    } else if (event.key === 'clone') {
      this.cloneRun(event.row.run);
    } else if (event.key === 'stop') {
      this.stopRun(event.row.run);
    }
  }

  toggleFilter(): void {
    this.filterExpanded = !this.filterExpanded;
  }

  /** `silent` refreshes keep the current rows on screen (no spinner, no error banner) - used by auto-refresh. */
  load(silent = false): void {
    this.clearPoll();
    this.loadSub?.unsubscribe();
    if (!silent) {
      this.loading = true;
      this.error = false;
    }
    this.persistToUrl();
    this.loadSub = this.service
      .getRuns({
        state: this.stateFilter,
        templateId: this.templateFilter === '' ? null : this.templateFilter,
        page: this.page,
        size: this.pageSize,
      })
      .pipe(
        takeUntil(this.destroy$),
        finalize(() => {
          if (!silent) {
            this.loading = false;
          }
          this.cdr.markForCheck();
        })
      )
      .subscribe({
        next: (res) => {
          this.runs = res.content;
          this.totalPages = res.totalPages;
          this.totalElements = res.totalElements;
          if (this.pageArr.length !== this.totalPages) {
            this.pageArr = Array.from({ length: this.totalPages }, (_, i) => i);
            this.hoverStates = this.pageArr.map(() => false);
          }
          this.error = false;
          this.rebuildRows();
          this.schedulePoll();
        },
        error: () => {
          if (silent) {
            this.schedulePoll(); // transient failure: keep the rows and try again
            return;
          }
          this.runs = [];
          this.rebuildRows();
          this.error = true;
        },
      });
  }

  reload(): void {
    this.page = 0;
    this.load();
  }

  clearFilters(): void {
    this.stateFilter = '';
    this.templateFilter = '';
    this.reload();
  }

  prevPage(): void {
    if (this.page > 0) {
      this.page--;
      this.load();
    }
  }

  nextPage(): void {
    if (this.page + 1 < this.totalPages) {
      this.page++;
      this.load();
    }
  }

  goToPage(oneBased: number): void {
    const target = oneBased - 1;
    if (target >= 0 && target < this.totalPages && target !== this.page) {
      this.page = target;
      this.load();
    }
  }

  showTemplates(): void {
    this.view = 'templates';
    this.clearPoll();
  }

  showRuns(): void {
    this.view = 'runs';
    this.load(true);
  }

  newRun(data: MtaasWizardData | null = null): void {
    this.dialog
      .open(MtaasWizardComponent, { width: '900px', panelClass: 'wizard-dialog', data })
      .afterClosed()
      .subscribe((result) => {
        if (result?.run?.runId) {
          this.showSubmittedRun();
        }
      });
  }

  /** After a submit the wizard already showed the success message: just list the runs unfiltered from page 1 (newest first). */
  showSubmittedRun(): void {
    this.view = 'runs';
    this.stateFilter = '';
    this.templateFilter = '';
    this.reload();
  }

  viewRun(run: MtaasRun): void {
    this.dialog
      .open(MtaasRunDetailComponent, { width: '900px', panelClass: 'wizard-dialog', data: { runId: run.runId } })
      .afterClosed()
      .subscribe((result) => {
        if (result?.clone) {
          this.newRun({ clone: result.clone });
        } else if (result?.stop) {
          this.stopRun(result.stop);
        } else {
          this.load(true); // the detail may have shown a newer state than the list
        }
      });
  }

  /** Confirm, stop the run, then reload the list (the view does not refresh by itself). */
  stopRun(run: MtaasRun): void {
    if (this.stopping.has(run.runId)) {
      return;
    }
    const name = run.displayName || run.runId;
    this.dialog
      .open(MtaasStopConfirmComponent, { width: '420px', data: { runName: name, state: run.state } })
      .afterClosed()
      .pipe(takeUntil(this.destroy$))
      .subscribe((confirmed) => {
        if (!confirmed) {
          return;
        }
        this.stopping.add(run.runId);
        this.service
          .stopRun(run.runId)
          .pipe(finalize(() => this.stopping.delete(run.runId)))
          .subscribe({
            next: () => {
              this.services.message(`Run ${name} stopped.`, 'success');
              this.load();
            },
            error: (err) => {
              this.services.message(`Unable to stop run ${name}: ${mapProblemDetails(err).detail}`, 'error');
              this.load(); // e.g. 409 because the run finished meanwhile: show its real state
            },
          });
      });
  }

  cloneRun(run: MtaasRun): void {
    this.service.getRun(run.runId).subscribe((detail) => this.newRun({ clone: detail }));
  }

  viewTemplate(template: MtaasTemplate): void {
    this.dialog
      .open(MtaasTemplateDetailComponent, { width: '800px', panelClass: 'wizard-dialog', data: { template } })
      .afterClosed()
      .subscribe((result) => {
        if (result?.startTemplate) {
          this.startTemplate(result.startTemplate);
        }
      });
  }

  startTemplate(template: MtaasTemplate): void {
    this.newRun({ templateId: template.id });
  }

  private schedulePoll(): void {
    this.clearPoll();
    if (this.view !== 'runs' || !this.runs.some((r) => isActiveRunState(r.state))) {
      return;
    }
    this.pollTimer = setTimeout(() => {
      this.pollTimer = null;
      if (typeof document !== 'undefined' && document.hidden) {
        this.schedulePoll(); // tab in background: wait without hitting the server
        return;
      }
      this.load(true);
    }, MtaasTabComponent.POLL_MS);
  }

  private clearPoll(): void {
    if (this.pollTimer) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  /** Run-list state lives in the URL (mtState, mtTemplate, mtPage) so refresh and back keep the same view. */
  private restoreFromUrl(): void {
    const q = this.route.snapshot.queryParamMap;
    const state = (q.get('mtState') ?? '').toUpperCase() as MtaasRunState;
    this.stateFilter = (this.states as readonly string[]).includes(state) ? state : '';
    const template = Number(q.get('mtTemplate'));
    this.templateFilter = q.get('mtTemplate') && Number.isInteger(template) && template > 0 ? template : '';
    const page = Number(q.get('mtPage'));
    this.page = Number.isInteger(page) && page > 1 ? page - 1 : 0;
  }

  private persistToUrl(): void {
    // replaceState (as the dashboard does) so the dashboard's queryParams subscription is not re-triggered.
    const url = this.router
      .createUrlTree([], {
        relativeTo: this.route,
        queryParams: {
          mtState: this.stateFilter || null,
          mtTemplate: this.templateFilter === '' ? null : this.templateFilter,
          mtPage: this.page > 0 ? this.page + 1 : null,
        },
        queryParamsHandling: 'merge',
      })
      .toString();
    this.location.replaceState(url);
  }

  private rebuildRows(): void {
    const term = (this.search || '').toLowerCase().trim();
    const source = term
      ? this.runs.filter(
          (r) =>
            (r.displayName || '').toLowerCase().includes(term) ||
            r.templateName.toLowerCase().includes(term) ||
            r.runId.toLowerCase().includes(term)
        )
      : this.runs;
    this.gridRows = source.map((run) => ({
      runId: run.runId,
      displayName: run.displayName || run.runId,
      templateLabel: `${run.templateName} v${run.templateVersion}`,
      datasetLabel: `${run.datasetId} ${run.datasetVersion}`,
      resourceLabel: this.resourceLabel(run),
      state: run.state,
      queuePosition: run.queuePosition,
      createdAt: run.createdAt,
      run,
    }));
  }

  private resourceLabel(run: MtaasRun): string {
    const gpu = run.gpus > 0 ? `${run.gpus} × ${run.gpuType ?? 'GPU'}` : 'CPU only';
    return `${gpu} · ${run.cpu} vCPU · ${run.memory}`;
  }

  private stateLabel(state: string, queuePosition?: number): string {
    const text = String(state || 'pending').charAt(0).toUpperCase() + String(state || 'pending').slice(1).toLowerCase();
    return state === 'QUEUED' && queuePosition ? `${text} · #${queuePosition}` : text;
  }

  private formatDate(value: string): string {
    if (!value) {
      return '-';
    }
    return new Date(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  }
}
