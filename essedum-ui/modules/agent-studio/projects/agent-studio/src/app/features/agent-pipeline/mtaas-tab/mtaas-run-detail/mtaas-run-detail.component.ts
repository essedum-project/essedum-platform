import { ChangeDetectorRef, Component, Inject, OnDestroy, OnInit } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { Subscription } from 'rxjs';
import {
  MtaasProblemDetails,
  MtaasResources,
  MtaasRunDetail,
  MtaasService,
  isActiveRunState,
  isStoppable,
  mapProblemDetails,
} from '../mtaas.service';

@Component({
  selector: 'app-mtaas-run-detail',
  templateUrl: './mtaas-run-detail.component.html',
  styleUrls: ['./mtaas-run-detail.component.scss'],
  standalone: false,
})
export class MtaasRunDetailComponent implements OnInit, OnDestroy {
  private static readonly POLL_MS = 5000;

  run: MtaasRunDetail | null = null;
  loading = false;
  problem: MtaasProblemDetails | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private loadSub: Subscription | null = null;

  constructor(
    @Inject(MAT_DIALOG_DATA) public data: { runId: string },
    private service: MtaasService,
    private dialogRef: MatDialogRef<MtaasRunDetailComponent>,
    private cdr: ChangeDetectorRef
  ) {}

  ngOnInit(): void {
    this.load();
  }

  ngOnDestroy(): void {
    this.clearPoll();
    this.loadSub?.unsubscribe();
  }

  get resources(): MtaasResources | null {
    return this.run
      ? { gpus: this.run.gpus, gpuType: this.run.gpuType, cpu: this.run.cpu, memory: this.run.memory }
      : null;
  }

  get paramEntries(): { key: string; value: unknown }[] {
    return Object.keys(this.run?.params ?? {}).map((key) => ({ key, value: this.run!.params[key] }));
  }

  /** Manual refresh shows the spinner; `silent` auto-refresh (active runs) updates the content in place. */
  load(silent = false): void {
    this.clearPoll();
    this.loadSub?.unsubscribe();
    if (!silent || !this.run) {
      this.loading = true;
      this.problem = null;
    }
    this.loadSub = this.service.getRun(this.data.runId).subscribe({
      next: (run) => {
        this.run = run;
        this.loading = false;
        this.problem = null;
        this.schedulePoll();
        this.cdr.markForCheck();
      },
      error: (err) => {
        this.loading = false;
        if (silent && this.run) {
          this.schedulePoll(); // keep showing the last state and retry
        } else {
          this.problem = mapProblemDetails(err);
        }
        this.cdr.markForCheck();
      },
    });
  }

  private schedulePoll(): void {
    this.clearPoll();
    if (!this.run || !isActiveRunState(this.run.state)) {
      return;
    }
    this.pollTimer = setTimeout(() => {
      this.pollTimer = null;
      this.load(true);
    }, MtaasRunDetailComponent.POLL_MS);
  }

  private clearPoll(): void {
    if (this.pollTimer) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  get canStop(): boolean {
    return !!this.run && isStoppable(this.run.state);
  }

  clone(): void {
    this.dialogRef.close({ clone: this.run });
  }

  /** The list owns confirm + stop + reload (same hand-off as clone), so close and let it take over. */
  stop(): void {
    this.dialogRef.close({ stop: this.run });
  }

  close(): void {
    this.dialogRef.close();
  }
}
