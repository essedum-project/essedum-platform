import { Component, Inject } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { MtaasRunState } from '../mtaas.service';

export interface MtaasStopConfirmData {
  runName: string;
  state: MtaasRunState;
}

/** Confirm before stopping a run. Closes with true when the user confirms, false otherwise. */
@Component({
  selector: 'app-mtaas-stop-confirm',
  template: `
    <h2 mat-dialog-title>Stop run?</h2>
    <mat-dialog-content>
      <p>Stop <strong>{{ data.runName }}</strong>?</p>
      <p class="hint">{{ consequence }}</p>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" (click)="dialogRef.close(false)">Keep run</button>
      <button mat-flat-button color="warn" type="button" cdkFocusInitial (click)="dialogRef.close(true)">
        <mat-icon>stop_circle</mat-icon>&nbsp;Stop run
      </button>
    </mat-dialog-actions>
  `,
  styles: [
    `
      .hint {
        font-size: 13px;
        color: #6b7280;
      }
    `,
  ],
  standalone: false,
})
export class MtaasStopConfirmComponent {
  constructor(
    public dialogRef: MatDialogRef<MtaasStopConfirmComponent, boolean>,
    @Inject(MAT_DIALOG_DATA) public data: MtaasStopConfirmData
  ) {}

  get consequence(): string {
    return this.data.state === 'QUEUED'
      ? 'It is removed from the queue and will not start. You can clone it to submit it again.'
      : 'Training is terminated and the run is marked Cancelled. You can clone it to submit it again.';
  }
}
