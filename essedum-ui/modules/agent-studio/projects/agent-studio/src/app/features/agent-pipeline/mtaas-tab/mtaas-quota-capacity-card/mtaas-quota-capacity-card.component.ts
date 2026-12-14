import { ChangeDetectionStrategy, Component, Input } from '@angular/core';
import { MtaasQuota } from '../mtaas.service';

@Component({
  selector: 'app-mtaas-quota-capacity-card',
  templateUrl: './mtaas-quota-capacity-card.component.html',
  styleUrls: ['./mtaas-quota-capacity-card.component.scss'],
  changeDetection: ChangeDetectionStrategy.OnPush,
  standalone: false,
})
export class MtaasQuotaCapacityCardComponent {
  /** gpu_quota of the project on the selected compute target. */
  @Input() quota: MtaasQuota | null = null;
  /** GPUs the project holds on the target (ADMITTED + RUNNING). */
  @Input() usedGpus = 0;
  /** Runs waiting on the selected target. */
  @Input() queuedRuns = 0;
  /** Where a run submitted now would land (priority DESC, queued_at ASC). */
  @Input() queuePosition?: number | null;
  @Input() targetSelected = false;

  get gpuPercent(): number {
    const max = this.quota?.maxConcurrentGpus ?? 0;
    return max > 0 ? Math.min(100, Math.round((this.usedGpus / max) * 100)) : 0;
  }

  get gpuLabel(): string {
    return `${this.usedGpus} / ${this.quota?.maxConcurrentGpus ?? 0} GPU`;
  }

  get emptyMessage(): string {
    return this.targetSelected
      ? 'No GPU quota is configured for this project on the selected target.'
      : 'Select a compute target to see quota and queue.';
  }
}
