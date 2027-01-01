import { ChangeDetectorRef, Component, EventEmitter, Input, OnDestroy, OnInit, Output } from '@angular/core';
import { Subject } from 'rxjs';
import { takeUntil } from 'rxjs/operators';
import { MtaasProblemDetails, MtaasService, MtaasTemplate, mapProblemDetails } from '../mtaas.service';

@Component({
  selector: 'app-mtaas-template-catalog',
  templateUrl: './mtaas-template-catalog.component.html',
  styleUrls: ['./mtaas-template-catalog.component.scss'],
  standalone: false,
})
export class MtaasTemplateCatalogComponent implements OnInit, OnDestroy {
  @Input() search = '';
  @Output() details = new EventEmitter<MtaasTemplate>();
  @Output() startRun = new EventEmitter<MtaasTemplate>();
  @Output() back = new EventEmitter<void>();

  templates: MtaasTemplate[] = [];
  loading = false;
  problem: MtaasProblemDetails | null = null;

  private destroy$ = new Subject<void>();

  constructor(private service: MtaasService, private cdr: ChangeDetectorRef) {}

  ngOnInit(): void {
    this.load();
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }

  get visibleTemplates(): MtaasTemplate[] {
    const term = (this.search || '').toLowerCase().trim();
    return this.templates.filter(
      (t) =>
        (!term ||
          t.name.toLowerCase().includes(term) ||
          t.description.toLowerCase().includes(term) ||
          (t.tags ?? []).some((tag) => tag.toLowerCase().includes(term)))
    );
  }

  trackById(_: number, template: MtaasTemplate): number {
    return template.id;
  }

  load(): void {
    this.loading = true;
    this.problem = null;
    this.service
      .getTemplates()
      .pipe(takeUntil(this.destroy$))
      .subscribe({
        next: (templates) => {
          this.templates = templates;
          this.loading = false;
          this.cdr.markForCheck();
        },
        error: (err) => {
          this.problem = mapProblemDetails(err);
          this.loading = false;
          this.cdr.markForCheck();
        },
      });
  }
}
