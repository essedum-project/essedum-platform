package com.lfn.icip.training.event;

/** Published when a run is accepted into the queue. */
public record RunQueuedEvent(String runUuid, Long projectId, Long computeTargetId) {
}
