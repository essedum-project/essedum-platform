package com.lfn.icip.training.executor;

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

	Capacity capacity(ComputeTarget target);

	/** Live cluster view (server version, node pools, nodes, GPU types) of the target's runtime. */
	ClusterInfo clusterInfo(ComputeTarget target);

	boolean health(ComputeTarget target);
}
