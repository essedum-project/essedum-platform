import { ChangeDetectionStrategy, Component, EventEmitter, Input, Output } from '@angular/core';
import { MtaasClusterInfo } from '../mtaas.service';

/** Live server info of the selected compute target's Kubernetes cluster (AKS), as reported by the training executor. */
@Component({
  selector: 'app-mtaas-cluster-info-card',
  templateUrl: './mtaas-cluster-info-card.component.html',
  styleUrls: ['./mtaas-cluster-info-card.component.scss'],
  changeDetection: ChangeDetectionStrategy.OnPush,
  standalone: false,
})
export class MtaasClusterInfoCardComponent {
  @Input() info: MtaasClusterInfo | null = null;
  @Input() loading = false;
  @Input() error: string | null = null;
  @Input() targetSelected = false;
  @Output() refresh = new EventEmitter<void>();

  showNodes = false;

  get gpuPercent(): number {
    const total = this.info?.totalGpus ?? 0;
    return total > 0 ? Math.round(((total - (this.info?.freeGpus ?? 0)) / total) * 100) : 0;
  }
}
