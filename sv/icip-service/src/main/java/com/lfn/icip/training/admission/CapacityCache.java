package com.lfn.icip.training.admission;

import java.time.Instant;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.stereotype.Component;

import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.executor.ExecutorClient;
import com.lfn.icip.training.executor.ExecutorDtos.Capacity;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.model.ComputeTarget;

import lombok.RequiredArgsConstructor;

/** Caches executor capacity per target (default 30 s) so admission never hammers the executor. */
@Component
@RequiredArgsConstructor
public class CapacityCache {

	private record Entry(Capacity capacity, Instant fetchedAt) {
	}

	private record InfoEntry(ClusterInfo info, Instant fetchedAt) {
	}

	private final ExecutorClient executor;
	private final TrainingProperties props;
	private final Map<Long, Entry> cache = new ConcurrentHashMap<>();
	private final Map<Long, InfoEntry> infoCache = new ConcurrentHashMap<>();

	public Capacity get(ComputeTarget target) {
		Entry e = cache.get(target.getId());
		if (e != null && e.fetchedAt().plus(props.getCapacityTtl()).isAfter(Instant.now())) {
			return e.capacity();
		}
		Capacity fresh = executor.capacity(target);
		cache.put(target.getId(), new Entry(fresh, Instant.now()));
		return fresh;
	}

	/** Live cluster view, cached with the same TTL as capacity. */
	public ClusterInfo clusterInfo(ComputeTarget target) {
		InfoEntry e = infoCache.get(target.getId());
		if (e != null && e.fetchedAt().plus(props.getCapacityTtl()).isAfter(Instant.now())) {
			return e.info();
		}
		ClusterInfo fresh = executor.clusterInfo(target);
		infoCache.put(target.getId(), new InfoEntry(fresh, Instant.now()));
		return fresh;
	}

	public void evict(Long targetId) {
		cache.remove(targetId);
		infoCache.remove(targetId);
	}
}
