package com.lfn.icip.training.executor;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Optional;

import com.lfn.icip.training.executor.ExecutorDtos.Capacity;
import com.lfn.icip.training.executor.ExecutorDtos.ClusterInfo;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskRequest;
import com.lfn.icip.training.executor.ExecutorDtos.CreateTaskResponse;
import com.lfn.icip.training.executor.ExecutorDtos.TaskSummary;
import com.lfn.icip.training.executor.ExecutorDtos.StatusResponse;
import com.lfn.icip.training.model.ComputeTarget;

/**
 * ICIP -> executor calls. Keep this interface stable: K8sGpuExecutorClient today,
 * CloudExecutorClient (SageMaker / Vertex / AzureML) later.
 */
public interface ExecutorClient {

	/** Creates the attempt's Job. Idempotent: a repeat for the same run and attempt returns the existing taskId. */
	CreateTaskResponse createTask(ComputeTarget target, CreateTaskRequest request);

	/** Empty when the executor no longer knows the task (404). */
	Optional<StatusResponse> getStatus(ComputeTarget target, String taskId);

	void stopTask(ComputeTarget target, String taskId);

	/** Every Job the executor holds for MTaaS runs (used by the orphan sweep). */
	List<TaskSummary> listTasks(ComputeTarget target);

	String logs(ComputeTarget target, String taskId, int tail, boolean follow);

	/**
	 * Opens the task's log as a byte stream (UTF-8 text) without buffering it. The connection is established before
	 * this returns, so a missing pod or an unreachable executor is reported here and not half way through a response.
	 * With {@code follow} the stream stays open and delivers new lines as the container writes them; it ends when
	 * the container ends, after an idle period, or at the configured maximum age. The caller must close the stream.
	 * <p>
	 * The default implementation reads {@link #logs} once, for executors that cannot stream.
	 *
	 * @return empty when the executor has no pod or task to read from yet (404)
	 */
	default Optional<InputStream> openLogStream(ComputeTarget target, String taskId, int tail, boolean follow) {
		String text = logs(target, taskId, tail, follow);
		return Optional.of(new ByteArrayInputStream((text == null ? "" : text).getBytes(StandardCharsets.UTF_8)));
	}

	Capacity capacity(ComputeTarget target);

	/** Live cluster view (server version, node pools, nodes, GPU types) of the target's runtime. */
	ClusterInfo clusterInfo(ComputeTarget target);

	boolean health(ComputeTarget target);
}
