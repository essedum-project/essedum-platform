import {
  HttpClient,
  HttpDownloadProgressEvent,
  HttpErrorResponse,
  HttpEventType,
  HttpHeaders,
  HttpParams,
  HttpResponse,
} from '@angular/common/http';
import { Injectable } from '@angular/core';
import { defer, Observable, throwError } from 'rxjs';
import { catchError, filter, map } from 'rxjs/operators';
import {
  ApiErrorDto,
  CheckpointsResponseDto,
  DeploymentEventsDto,
  DeploymentStatusDto,
  LogStreamOptions,
  MetricSeriesDto,
  OperationAcceptedDto,
} from './deployment-monitor.models';

/*
 * Maps 1:1 to the endpoints in docs/FRONTEND-DEPLOY-APIS.txt.
 *   getStatus         GET  /api/aip/training/deployments/{id}
 *   getEvents         GET  /api/aip/training/deployments/{id}/events
 *   getMetrics        GET  /api/aip/training/deployments/{id}/metrics
 *   getCheckpoints    GET  /api/aip/training/deployments/{id}/checkpoints
 *   streamLogs        GET  /api/aip/training/deployments/{id}/logs/stream
 *   stop              POST /api/aip/training/deployments/{id}/stop
 *   resume            POST /api/aip/training/deployments/{id}/resume
 *   retryRegistration POST /api/aip/training/deployments/{id}/registration/retry
 */
const BASE_URL = '/api/aip/training/deployments';

const UNAVAILABLE_DETAIL = 'Deployment monitoring service is not available';
const FORBIDDEN_DETAIL = 'Access denied. You do not have permission to view this deployment';

@Injectable({ providedIn: 'root' })
export class DeploymentMonitorService {
  constructor(private http: HttpClient) {}

  getStatus(id: string): Observable<DeploymentStatusDto> {
    const org = this.selectedOrgName();
    const params = org ? new HttpParams().set('org', org) : undefined;
    return this.get<DeploymentStatusDto>(this.url(id), params);
  }

  getEvents(id: string, afterSequence: number, limit = 50): Observable<DeploymentEventsDto> {
    const params = new HttpParams()
      .set('afterSequence', String(afterSequence))
      .set('limit', String(limit));
    return this.get<DeploymentEventsDto>(this.url(id, 'events'), params);
  }

  getMetrics(id: string, name: string): Observable<MetricSeriesDto> {
    return this.get<MetricSeriesDto>(this.url(id, 'metrics'), new HttpParams().set('name', name));
  }

  getCheckpoints(id: string): Observable<CheckpointsResponseDto> {
    return this.get<CheckpointsResponseDto>(this.url(id, 'checkpoints'));
  }

  /**
   * Live log of the deployment's training run as text. Emits only the text received since the previous emission
   * and completes when the server closes the stream. The request goes through HttpClient so the auth and project
   * headers are sent; `partialText` gives the cumulative body while the response is still open.
   * Errors are ApiErrorDto: 404 with code LOGS_UNAVAILABLE for container deployments, plain 404 while the pod does
   * not exist yet, 429 when too many streams are open.
   */
  streamLogs(id: string, opts: LogStreamOptions): Observable<string> {
    return defer(() => {
      let params = new HttpParams().set('tail', String(opts.tail)).set('follow', String(opts.follow));
      if (opts.attempt) params = params.set('attempt', String(opts.attempt));
      let seen = 0;
      return this.http
        .get(this.url(id, 'logs', 'stream'), { params, responseType: 'text', observe: 'events', reportProgress: true })
        .pipe(
          filter((ev): ev is HttpDownloadProgressEvent | HttpResponse<string> =>
            ev.type === HttpEventType.DownloadProgress || ev.type === HttpEventType.Response),
          map(ev => {
            const text = ev.type === HttpEventType.Response ? (ev.body ?? '') : (ev.partialText ?? '');
            const delta = text.length > seen ? text.slice(seen) : '';
            seen = Math.max(seen, text.length);
            return delta;
          }),
          filter(delta => delta.length > 0),
          catchError(e => this.toApiError(e)),
        );
    });
  }

  stop(id: string): Observable<OperationAcceptedDto> {
    return this.post<OperationAcceptedDto>(this.url(id, 'stop'), {});
  }

  resume(id: string, checkpointId: string): Observable<OperationAcceptedDto> {
    return this.post<OperationAcceptedDto>(this.url(id, 'resume'), { checkpointId });
  }

  retryRegistration(id: string): Observable<OperationAcceptedDto> {
    return this.post<OperationAcceptedDto>(this.url(id, 'registration', 'retry'), {});
  }

  /** The org the user has selected; models are registered under it so they show on the Models screen. */
  private selectedOrgName(): string | null {
    const raw = sessionStorage.getItem('organization');
    if (!raw) {
      return null;
    }
    try {
      const org = JSON.parse(raw);
      return typeof org === 'string' ? org : (typeof org?.name === 'string' ? org.name : null);
    } catch {
      return raw;
    }
  }

  private url(id: string, ...segments: string[]): string {
    return [BASE_URL, encodeURIComponent(id), ...segments].join('/');
  }

  private get<T>(url: string, params?: HttpParams): Observable<T> {
    return this.http.get<T>(url, { params }).pipe(catchError(e => this.toApiError(e)));
  }

  private post<T>(url: string, body: unknown): Observable<T> {
    const headers = new HttpHeaders({ 'Idempotency-Key': this.newKey() });
    return this.http.post<T>(url, body, { headers }).pipe(catchError(e => this.toApiError(e)));
  }

  private toApiError(e: HttpErrorResponse): Observable<never> {
    const status = e?.status ?? 0;
    // Text responses (the log stream) carry the problem+json body as a string.
    const body = typeof e?.error === 'string' ? this.parseJson(e.error) : e?.error;
    const err: ApiErrorDto = {
      status,
      code: body?.code ?? (status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE'),
      detail: status === 403 ? FORBIDDEN_DETAIL : body?.detail || UNAVAILABLE_DETAIL,
      retryable: status === 0 || status >= 500,
    };
    return throwError(() => err);
  }

  private parseJson(text: string): any {
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  }

  private newKey(): string {
    const c = (globalThis as any).crypto;
    return c?.randomUUID ? c.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
}
