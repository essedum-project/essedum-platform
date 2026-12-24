package com.lfn.icip.training.service;

import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.Deque;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.util.UriComponentsBuilder;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.lfn.icip.icipwebeditor.folder.service.ICIPFolderService;
import com.lfn.icip.icipwebeditor.model.ICIPMLFederatedModel;
import com.lfn.icip.icipwebeditor.model.ICIPNativeScript;
import com.lfn.icip.icipwebeditor.model.ICIPStreamingServices;
import com.lfn.icip.icipwebeditor.model.dto.ICIPMLFederatedModelDTO;
import com.lfn.icip.icipwebeditor.service.IICIPMLFederatedModelService;
import com.lfn.icip.icipwebeditor.service.IICIPNativeScriptService;
import com.lfn.icip.icipwebeditor.service.IICIPStreamingServiceService;
import com.lfn.icip.training.config.TrainingProperties;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentCheckpoints;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentOperation;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvent;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvents;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricPoint;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricSeries;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentRegistration;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStatus;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStep;
import com.lfn.icip.training.exception.TrainingException.ExecutorUnavailableException;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;
import com.lfn.icip.training.service.TrainingRunService.LogStream;

import lombok.extern.slf4j.Slf4j;

/**
 * Read-only monitor for pipelines deployed as containers (Deploy as Container), which have no training run.
 * The deployment is found by name in the container namespaces and its state, activity and CPU/memory come live
 * from the Kubernetes API (read-only role, see aks-deployment/monitor-rbac.yml). If the API is not reachable the
 * status falls back to the builder-deployer listing. Unknown names still produce the usual 404.
 */
@Slf4j
@Service
public class ContainerDeploymentMonitor {

	private static final String SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount/";
	private static final String RESUME_REPLICAS_ANNOTATION = "essedum.io/resume-replicas";
	private static final int CONNECT_TIMEOUT_MS = 5000;
	/** A log that is not followed is read to its end; this is how long it may stall mid-read. */
	private static final int NON_FOLLOW_READ_TIMEOUT_MS = 15000;
	private static final int MAX_SAMPLES = 60;
	private static final long MIN_SAMPLE_GAP_MS = 5000;
	private static final Set<String> BAD_WAITING = Set.of("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull",
			"CreateContainerConfigError", "CreateContainerError", "InvalidImageName");

	private final RestTemplate restTemplate = new RestTemplate();
	@Autowired
	private IICIPMLFederatedModelService models;
	@Autowired
	private ICIPFolderService folderService;
	@Autowired
	private IICIPNativeScriptService nativeScripts;
	@Autowired
	private IICIPStreamingServiceService streamingServices;
	/** Same bucket and MinIO connection the Deploy as Container flow puts the pipeline zip in. */
	@Value("${icip.container.minio.bucket:aiptest}")
	private String sourceBucket;
	@Value("${fileserver.minio.url:}")
	private String minioUrl;
	@Value("${fileserver.minio.access-key:}")
	private String minioAccessKey;
	@Value("${fileserver.minio.secret-key:}")
	private String minioSecretKey;
	/** When the source upload was last attempted per org/deployment, so a pipeline without scripts is not retried on every poll. */
	private final Map<String, Long> sourceTried = new ConcurrentHashMap<>();
	private static final long SOURCE_RETRY_MS = 10 * 60 * 1000L;
	private final ObjectMapper mapper = new ObjectMapper();
	private final Map<String, Deque<long[]>> samples = new ConcurrentHashMap<>();
	private volatile HttpClient httpClient;
	private volatile SSLContext sslContext;
	@Autowired
	private TrainingProperties props;

	@Value("${icip.container.deployer.url:}")
	private String deployerUrl;

	@Value("${icip.container.namespace.pipeline:vibe-pipelines}")
	private String pipelineNamespace;

	@Value("${icip.container.namespace.training:vibe-training}")
	private String trainingNamespace;

	@Value("${icip.container.monitor.extra-namespaces:vibe-agents,vibe-apps,vibe-mcp}")
	private String extraNamespaces;

	/** What was found for a name: the namespace plus the deployment, its pods and replica sets. */
	private record Found(String namespace, JsonNode deployment, List<JsonNode> pods, JsonNode metrics,
			List<JsonNode> replicaSets) {
	}

	public DeploymentStatus status(String name, String org) {
		Found f = locate(name);
		if (f == null) {
			return deployerStatus(name);
		}
		sample(f);
		JsonNode dep = f.deployment();
		int desired = dep.path("spec").path("replicas").asInt(1);
		int ready = dep.path("status").path("readyReplicas").asInt(0);
		int updated = dep.path("status").path("updatedReplicas").asInt(0);
		String failure = failureOf(dep, f.pods());
		String state;
		String message;
		if (desired == 0) {
			state = "STOPPED";
			message = "Deployment is scaled to zero";
		} else if (failure != null) {
			state = "FAILED";
			message = failure;
		} else if (ready >= desired && updated >= desired) {
			state = "RUNNING";
			message = "Deployment is running (" + ready + "/" + desired + " replicas ready)";
		} else {
			state = "DEPLOYING";
			message = "Deployment is starting (" + ready + "/" + desired + " replicas ready)";
		}
		boolean scheduled = f.pods().stream().anyMatch(p -> condition(p, "PodScheduled"));
		boolean started = f.pods().stream().anyMatch(this::containerStarted);
		boolean isReady = desired > 0 && ready >= desired;
		boolean failed = failure != null;
		List<DeploymentStep> steps = List.of(
				new DeploymentStep("Pod scheduled", step(scheduled, desired == 0, failed && !scheduled)),
				new DeploymentStep("Container started", step(started, desired == 0, failed && !started)),
				new DeploymentStep("Replicas ready", step(isReady, desired == 0, failed && !isReady)));
		String created = dep.path("metadata").path("creationTimestamp").asText(null);
		List<String> actions = desired == 0 ? List.of("RESUME") : List.of("STOP");
		return new DeploymentStatus(name, state, message, created, null, failed ? failure : null, steps,
				registrationOf(f, name, state, org), actions, System.currentTimeMillis());
	}

	/** Looks up the deployment as a model in the org (saving it once while running) and reports its name and id. */
	private DeploymentRegistration registrationOf(Found f, String name, String state, String org) {
		String modelOrg = org == null || org.isBlank() ? f.namespace() : org;
		try {
			List<ICIPMLFederatedModelDTO> existing = models.getModelByFedModelNameAndOrg(name, modelOrg);
			// With several versions (v1, v2, ...) the newest one is the registration the monitor reports.
			ICIPMLFederatedModelDTO model = latestVersion(existing);
			if (model == null && "RUNNING".equals(state)) {
				model = saveModel(name, modelOrg);
			} else if (model != null) {
				model = withSourcePath(model, name, modelOrg);
			}
			return model == null ? new DeploymentRegistration("NONE", null, null)
					: new DeploymentRegistration("REGISTERED", String.valueOf(model.getId()), displayName(model), null);
		} catch (Exception e) {
			log.warn("Model registration failed for container deployment {}: {}", name, e.getMessage());
			return new DeploymentRegistration("FAILED", null, null, e.getMessage());
		}
	}

	private ICIPMLFederatedModelDTO saveModel(String name, String org) {
		ICIPMLFederatedModel model = new ICIPMLFederatedModel();
		model.setModelName(name);
		model.setOrganisation(org);
		model.setDescription("Container deployment " + name);
		model.setVersion("1");
		model.setModelType("container");
		model.setCreatedBy("container-monitor");
		model.setCreatedOn(Timestamp.from(Instant.now()));
		// The registered model points at the pipeline's source in MinIO, like a trained model points at its artifacts.
		String source = sourceAttributes(name, org, null);
		if (source != null) {
			model.setAttributes(source);
		}
		models.savemodel(model);
		return latestVersion(models.getModelByFedModelNameAndOrg(name, org));
	}

	// ---- model path and version -------------------------------------------

	/** The newest version of a model by number (v10 after v9), the highest id when versions are not numbers. */
	static ICIPMLFederatedModelDTO latestVersion(List<ICIPMLFederatedModelDTO> versions) {
		if (versions == null || versions.isEmpty()) {
			return null;
		}
		return versions.stream()
				.max(Comparator.comparingLong((ICIPMLFederatedModelDTO m) -> versionNumber(m.getVersion()))
						.thenComparing(m -> m.getId() == null ? 0 : m.getId()))
				.orElse(null);
	}

	/** First whole number in a version label ("1", "v2", "V10") or -1 when it has none. */
	static long versionNumber(String version) {
		if (version == null) {
			return -1;
		}
		java.util.regex.Matcher m = java.util.regex.Pattern.compile("\\d+").matcher(version);
		return m.find() ? Long.parseLong(m.group()) : -1;
	}

	/** "data-feature v2": the model name with its version when it has one, otherwise just the name. */
	static String displayName(ICIPMLFederatedModelDTO model) {
		String version = model.getVersion() == null ? "" : model.getVersion().trim();
		if (version.isEmpty()) {
			return model.getName();
		}
		return model.getName() + " v" + version.replaceFirst("^[vV]", "");
	}

	/** True when the attributes already hold the bucket, path and object the Model Path is read from. */
	boolean hasPath(String attributes) {
		if (attributes == null || attributes.isBlank()) {
			return false;
		}
		try {
			JsonNode n = mapper.readTree(attributes);
			return !n.path("bucket").asText("").isBlank() && !n.path("path").asText("").isBlank()
					&& !n.path("object").asText("").isBlank();
		} catch (Exception e) {
			return false;
		}
	}

	/** The attributes JSON with bucket, path and object set, keeping any other fields an existing value had. */
	String withPath(String existing, String bucket, String path, String object) {
		ObjectNode node = mapper.createObjectNode();
		try {
			if (existing != null && !existing.isBlank() && mapper.readTree(existing) instanceof ObjectNode o) {
				node = o;
			}
		} catch (Exception ignored) {
			// not JSON: start from an empty object
		}
		node.put("bucket", bucket).put("path", path).put("object", object);
		return node.toString();
	}

	/** Fills in the Model Path of a model that was registered without one, once (see {@link #sourceAttributes}). */
	private ICIPMLFederatedModelDTO withSourcePath(ICIPMLFederatedModelDTO model, String deployment, String org) {
		if (hasPath(model.getAttributes())) {
			return model;
		}
		String attributes = sourceAttributes(deployment, org, model.getAttributes());
		if (attributes != null && models.updateAttributes(model.getId(), attributes)) {
			model.setAttributes(attributes);
		}
		return model;
	}

	/**
	 * Uploads the deployed pipeline's scripts to MinIO the way Deploy as Container does (a zip named after the
	 * deployment, in a new {@code ai-pipeline-scripts/<uuid>/} folder of the container bucket) and returns the
	 * attributes with that location, or null when the pipeline has no scripts or the upload failed. Each deployment
	 * is tried at most once every few minutes, so a pipeline without scripts does not cost an upload attempt per poll.
	 */
	private String sourceAttributes(String deployment, String org, String existingAttributes) {
		String key = org + "/" + deployment;
		long now = System.currentTimeMillis();
		boolean[] attempt = { false };
		sourceTried.compute(key, (k, last) -> {
			if (last == null || now - last >= SOURCE_RETRY_MS) {
				attempt[0] = true;
				return now;
			}
			return last;
		});
		if (!attempt[0]) {
			return null;
		}
		try {
			String cname = null;
			List<ICIPNativeScript> py = List.of();
			for (String candidate : pipelineNames(deployment, org)) {
				py = pythonScripts(candidate, org);
				if (!py.isEmpty()) {
					cname = candidate;
					break;
				}
			}
			if (py.isEmpty()) {
				log.info("No scripts found for container deployment {}; its model has no source path", deployment);
				return null;
			}
			String folder = "ai-pipeline-scripts/" + UUID.randomUUID();
			String object = deployment + ".zip";
			if (minioUrl == null || minioUrl.isBlank() || minioAccessKey == null || minioAccessKey.isBlank()
					|| minioSecretKey == null || minioSecretKey.isBlank()) {
				log.warn("MinIO is not configured (fileserver.minio.*); container deployment {} has no source path", deployment);
				return null;
			}
			if (!folderService.pushZipToMinIO(null, zip(py), sourceBucket, folder + "/" + object, cname, org, minioUrl,
					minioAccessKey, minioSecretKey)) {
				return null;
			}
			return withPath(existingAttributes, sourceBucket, folder, object);
		} catch (Exception e) {
			log.warn("Could not upload the source of container deployment {} to MinIO: {}", deployment, e.getMessage());
			return null;
		}
	}

	/** The pipelines a deployment name can belong to: the ones with that alias, then the name itself. */
	private List<String> pipelineNames(String deployment, String org) {
		List<String> names = new ArrayList<>();
		try {
			List<ICIPStreamingServices> byAlias = streamingServices.getPipelinesByAliasAndOrg(deployment, org);
			if (byAlias != null) {
				byAlias.forEach(p -> names.add(p.getName()));
			}
		} catch (Exception e) {
			log.debug("Alias lookup for {} failed: {}", deployment, e.getMessage());
		}
		names.add(deployment);
		return names;
	}

	/** The pipeline's .py scripts, which are what the container runs (same filter as Deploy as Container). */
	private List<ICIPNativeScript> pythonScripts(String cname, String org) {
		List<ICIPNativeScript> scripts = nativeScripts.findByOrgAndName(cname, org);
		if (scripts == null) {
			return List.of();
		}
		return scripts.stream().filter(s -> s.getFilename() != null && s.getFilename().toLowerCase().endsWith(".py")
				&& s.getFilescript() != null).collect(Collectors.toList());
	}

	private static byte[] zip(List<ICIPNativeScript> scripts) throws Exception {
		ByteArrayOutputStream bos = new ByteArrayOutputStream();
		try (ZipOutputStream zos = new ZipOutputStream(bos)) {
			for (ICIPNativeScript script : scripts) {
				zos.putNextEntry(new ZipEntry(script.getFilename()));
				try (InputStream is = script.getFilescript().getBinaryStream()) {
					is.transferTo(zos);
				}
				zos.closeEntry();
			}
		}
		return bos.toByteArray();
	}

	/** Scales the deployment to zero and remembers the replica count so resume can restore it. */
	public DeploymentOperation stop(String name) {
		Found f = requireFound(name);
		int desired = f.deployment().path("spec").path("replicas").asInt(1);
		try {
			patchReplicas(f.namespace(), name, 0, desired > 0 ? String.valueOf(desired) : null);
		} catch (Exception e) {
			throw new IllegalStateException("Could not stop deployment " + name + ": " + e.getMessage(), e);
		}
		return operation(name, "STOPPED");
	}

	/** Scales the deployment back to the replica count saved by stop, or to one replica if none was saved. */
	public DeploymentOperation resume(String name) {
		Found f = requireFound(name);
		String saved = f.deployment().path("metadata").path("annotations").path(RESUME_REPLICAS_ANNOTATION).asText("");
		int replicas = saved.matches("[1-9][0-9]*") ? Integer.parseInt(saved) : 1;
		try {
			patchReplicas(f.namespace(), name, replicas, null);
		} catch (Exception e) {
			throw new IllegalStateException("Could not resume deployment " + name + ": " + e.getMessage(), e);
		}
		return operation(name, "DEPLOYING");
	}

	private Found requireFound(String name) {
		Found f = locate(name);
		if (f == null) {
			throw new ResourceNotFoundException("Run not found");
		}
		return f;
	}

	private void patchReplicas(String namespace, String name, int replicas, String resumeReplicas) throws Exception {
		ObjectNode body = mapper.createObjectNode();
		body.putObject("spec").put("replicas", replicas);
		if (resumeReplicas != null) {
			body.putObject("metadata").putObject("annotations").put(RESUME_REPLICAS_ANNOTATION, resumeReplicas);
		}
		k8sPatch("/apis/apps/v1/namespaces/" + namespace + "/deployments/" + sanitize(name), mapper.writeValueAsString(body));
	}

	private static DeploymentOperation operation(String name, String state) {
		return new DeploymentOperation(UUID.randomUUID().toString(), name, state, null, null,
				new DeploymentRegistration("NONE", null, null));
	}

	public DeploymentEvents events(String name, long afterSequence) {
		Found f = locate(name);
		if (f == null) {
			find(name);
			return new DeploymentEvents(List.of(), afterSequence);
		}
		sample(f);
		List<DeploymentEvent> out = new ArrayList<>();
		List<JsonNode> kubeEvents = relatedEvents(f);
		for (JsonNode e : kubeEvents) {
			String state = stateOf(e.path("reason").asText());
			long seq = eventMillis(e);
			if (state != null && seq > afterSequence) {
				out.add(new DeploymentEvent(seq, "STATE_CHANGED", state, null, null, Instant.ofEpochMilli(seq).toString()));
			}
		}
		// Kubernetes expires events after about an hour; the pods keep their own start times, so use those instead.
		if (kubeEvents.stream().noneMatch(e -> stateOf(e.path("reason").asText()) != null)) {
			for (DeploymentEvent e : podActivity(f)) {
				if (e.sequence() > afterSequence) {
					out.add(e);
				}
			}
		}
		Deque<long[]> s = samples.get(key(f));
		if (s != null) {
			synchronized (s) {
				for (long[] p : s) {
					if (p[0] > afterSequence) {
						String ts = Instant.ofEpochMilli(p[0]).toString();
						out.add(new DeploymentEvent(p[0], "METRIC", null, "cpu (millicores)", (double) p[1], ts));
						out.add(new DeploymentEvent(p[0], "METRIC", null, "memory (MiB)", (double) p[2], ts));
					}
				}
			}
		}
		out.sort(Comparator.comparing(DeploymentEvent::sequence));
		List<DeploymentEvent> tail = out.size() > 50 ? out.subList(out.size() - 50, out.size()) : out;
		long latest = tail.isEmpty() ? afterSequence : tail.get(tail.size() - 1).sequence();
		return new DeploymentEvents(new ArrayList<>(tail), latest);
	}

	/** metric is the series asked for (cpu or memory); the training default "loss" is served as cpu. */
	public DeploymentMetricSeries metrics(String name, String metric) {
		Found f = locate(name);
		if (f == null) {
			find(name);
			return new DeploymentMetricSeries("cpu", "millicores", List.of());
		}
		sample(f);
		boolean memory = metric != null && metric.toLowerCase().startsWith("mem");
		List<DeploymentMetricPoint> points = new ArrayList<>();
		Deque<long[]> s = samples.get(key(f));
		if (s != null) {
			synchronized (s) {
				long i = 0;
				for (long[] p : s) {
					points.add(new DeploymentMetricPoint(i++, (double) (memory ? p[2] : p[1]),
							Instant.ofEpochMilli(p[0]).toString()));
				}
			}
		}
		return new DeploymentMetricSeries(memory ? "memory" : "cpu", memory ? "MiB" : "millicores", points);
	}

	public DeploymentCheckpoints checkpoints(String name) {
		if (locate(name) == null) {
			find(name);
		}
		// Checkpoints are only recorded for training runs (CHECKPOINT_SAVED events). A container deployment has no run,
		// so say so explicitly instead of returning an empty list that looks like "not implemented".
		return new DeploymentCheckpoints(List.of(),
				"Checkpoints are not tracked for container deployments. They are only recorded for training runs.");
	}

	/**
	 * Opens the log of the newest live pod of a container deployment from the Kubernetes API, so the Monitor tab can
	 * show what the container itself prints (a container deployment has no training run, hence no executor log).
	 * <p>
	 * Empty when no deployment of that name exists (or the API is not reachable for the lookup), so the caller can
	 * try another source. {@link ResourceNotFoundException} means the deployment exists but has no readable log yet
	 * (no pod, or its container has not started): clients keep polling on that one. A pod that is crash-looping
	 * serves the log of its last run instead, which is the one that explains the failure.
	 */
	public Optional<LogStream> openLogStream(String name, Integer tail, boolean follow) {
		Found f = locate(name, false);
		if (f == null) {
			return Optional.empty();
		}
		JsonNode pod = logPod(f.pods());
		if (pod == null) {
			throw new ResourceNotFoundException("No pod yet for this deployment");
		}
		String podName = pod.path("metadata").path("name").asText();
		String container = pod.path("spec").path("containers").path(0).path("name").asText("");
		boolean previous = crashLooping(pod, container);
		StringBuilder path = new StringBuilder("/api/v1/namespaces/").append(f.namespace()).append("/pods/")
				.append(podName).append("/log?tailLines=").append(TrainingRunService.clampLogTail(tail));
		if (!container.isEmpty()) {
			path.append("&container=").append(URLEncoder.encode(container, StandardCharsets.UTF_8));
		}
		if (previous) {
			// Kubernetes does not serve a followed log of a terminated container.
			path.append("&previous=true");
		} else if (follow) {
			path.append("&follow=true");
		}
		// Same limits as the executor's log stream: a followed log whose pod stays silent for the idle timeout, or that
		// reaches the maximum age, ends cleanly and the client reconnects. Without them a quiet pod would hold this
		// request thread and one of the user's stream slots for as long as the pod lives, even after the browser left.
		TrainingProperties.LogStream limits = props.getLogStream();
		HttpURLConnection conn = null;
		int status;
		try {
			conn = apiConnection(path.toString(), follow ? millis(limits.getIdleTimeout()) : NON_FOLLOW_READ_TIMEOUT_MS);
			try {
				status = conn.getResponseCode();
			} catch (SocketTimeoutException silent) {
				if (!follow) {
					throw silent;
				}
				// Followed and nothing written yet: not an outage, the pod is just quiet. End empty so the client retries.
				conn.disconnect();
				return Optional.of(new LogStream(name, 1, InputStream.nullInputStream()));
			}
		} catch (Exception e) {
			if (conn != null) {
				conn.disconnect();
			}
			log.warn("Could not open the log of pod {} for container deployment {}: {}", podName, name, e.getMessage());
			throw new ExecutorUnavailableException("Could not reach the Kubernetes API to read the pod log");
		}
		if (status != 200) {
			throw logOpenFailure(conn, status, name, podName);
		}
		try {
			long deadline = follow ? System.nanoTime() + limits.getMaxDuration().toNanos() : 0L;
			return Optional.of(new LogStream(name, 1, new PodLogStream(conn, conn.getInputStream(), follow, deadline)));
		} catch (IOException e) {
			conn.disconnect();
			log.warn("Could not read the log of pod {} for container deployment {}: {}", podName, name, e.getMessage());
			throw new ExecutorUnavailableException("Could not reach the Kubernetes API to read the pod log");
		}
	}

	/** Maps a non-200 answer of the pod log call to the error the client should see, and closes the connection. */
	private RuntimeException logOpenFailure(HttpURLConnection conn, int status, String name, String podName) {
		String message = "";
		try (InputStream in = conn.getErrorStream()) {
			if (in != null) {
				message = mapper.readTree(in.readNBytes(8192)).path("message").asText("");
			}
		} catch (Exception ignored) {
			// no readable body: fall back to the status code alone
		} finally {
			conn.disconnect();
		}
		log.warn("Kubernetes answered {} for the log of pod {} (deployment {}): {}", status, podName, name, message);
		return logOpenError(status, message);
	}

	/**
	 * The pod log body. Closing it disconnects the socket (a followed log never ends on its own, so a normal close
	 * would wait for it). When following, the idle timeout (a socket read timeout) or the maximum age ends it with a
	 * normal end-of-file instead of an error, because the client is expected to reconnect.
	 */
	static final class PodLogStream extends FilterInputStream {

		private final HttpURLConnection conn;
		private final boolean follow;
		private final long deadlineNanos;

		PodLogStream(HttpURLConnection conn, InputStream in, boolean follow, long deadlineNanos) {
			super(in);
			this.conn = conn;
			this.follow = follow;
			this.deadlineNanos = deadlineNanos;
		}

		@Override
		public int read() throws IOException {
			byte[] one = new byte[1];
			int n = read(one, 0, 1);
			return n < 0 ? -1 : one[0] & 0xff;
		}

		@Override
		public int read(byte[] b, int off, int len) throws IOException {
			if (follow && System.nanoTime() - deadlineNanos >= 0) {
				return -1;
			}
			try {
				return in.read(b, off, len);
			} catch (SocketTimeoutException idle) {
				if (follow) {
					return -1;
				}
				throw idle;
			}
		}

		@Override
		public void close() throws IOException {
			conn.disconnect();
			try {
				in.close();
			} catch (IOException ignored) {
				// the socket is already gone; nothing useful to report
			}
		}
	}

	private static int millis(Duration d) {
		return (int) Math.min(Integer.MAX_VALUE, Math.max(1L, d.toMillis()));
	}

	/** 400 is what Kubernetes says while a container is still being created, 404 when the pod just went away. */
	static RuntimeException logOpenError(int status, String message) {
		return switch (status) {
			case 400, 404 -> new ResourceNotFoundException(
					message == null || message.isBlank() ? "No pod yet for this deployment"
							: "Container is not ready yet: " + message);
			case 401, 403 -> new ExecutorUnavailableException(
					"The cluster does not allow reading pod logs here (the service account needs 'get' on pods/log)");
			default -> new ExecutorUnavailableException("The Kubernetes API answered " + status + " for the pod log");
		};
	}

	/** The pod to read: not terminating first, then running, then the newest. Null when there are no pods. */
	static JsonNode logPod(List<JsonNode> pods) {
		return pods.stream()
				.max(Comparator.comparing((JsonNode p) -> !p.path("metadata").has("deletionTimestamp"))
						.thenComparing(p -> "Running".equals(p.path("status").path("phase").asText()))
						.thenComparing(p -> p.path("metadata").path("creationTimestamp").asText("")))
				.orElse(null);
	}

	/** True when the container is waiting in a crash loop and has a previous run whose log can be read. */
	static boolean crashLooping(JsonNode pod, String container) {
		for (JsonNode c : pod.path("status").path("containerStatuses")) {
			if (container.equals(c.path("name").asText())
					&& "CrashLoopBackOff".equals(c.path("state").path("waiting").path("reason").asText(""))
					&& c.path("lastState").has("terminated")) {
				return true;
			}
		}
		return false;
	}

	// ---- Kubernetes ------------------------------------------------------

	private List<String> namespaces() {
		List<String> ns = new ArrayList<>(List.of(pipelineNamespace, trainingNamespace));
		for (String n : (extraNamespaces == null ? "" : extraNamespaces).split(",")) {
			if (!n.isBlank() && !ns.contains(n.trim())) {
				ns.add(n.trim());
			}
		}
		return ns;
	}

	/** The deployment and its live pods, or null when the Kubernetes API is unavailable or has no such deployment. */
	private Found locate(String name) {
		return locate(name, true);
	}

	/**
	 * As {@link #locate(String)}. With {@code full} false the replica sets and pod metrics are not fetched, which is
	 * all a caller that only needs the deployment and its pods (the log stream) has to pay for.
	 */
	private Found locate(String name, boolean full) {
		String wanted = sanitize(name);
		for (String ns : namespaces()) {
			try {
				JsonNode dep = k8s("/apis/apps/v1/namespaces/" + ns + "/deployments/" + wanted);
				if (dep == null) {
					continue;
				}
				String selector = selectorOf(dep);
				String q = selector.isEmpty() ? ""
						: "?labelSelector=" + URLEncoder.encode(selector, StandardCharsets.UTF_8);
				List<JsonNode> pods = items(k8s("/api/v1/namespaces/" + ns + "/pods" + q));
				List<JsonNode> sets = full ? items(k8s("/apis/apps/v1/namespaces/" + ns + "/replicasets" + q)) : List.of();
				JsonNode metrics = null;
				if (full) {
					try {
						metrics = k8s("/apis/metrics.k8s.io/v1beta1/namespaces/" + ns + "/pods" + q);
					} catch (Exception e) {
						log.debug("Pod metrics unavailable for {}: {}", name, e.getMessage());
					}
				}
				return new Found(ns, dep, pods, metrics, sets);
			} catch (Exception e) {
				log.warn("Kubernetes lookup for container deployment {} in {} failed: {}", name, ns, e.getMessage());
			}
		}
		return null;
	}

	private List<JsonNode> relatedEvents(Found f) {
		Set<String> names = new HashSet<>();
		names.add(f.deployment().path("metadata").path("name").asText());
		f.pods().forEach(p -> names.add(p.path("metadata").path("name").asText()));
		f.replicaSets().forEach(r -> names.add(r.path("metadata").path("name").asText()));
		try {
			return items(k8s("/api/v1/namespaces/" + f.namespace() + "/events")).stream()
					.filter(e -> names.contains(e.path("involvedObject").path("name").asText()))
					.collect(Collectors.toList());
		} catch (Exception e) {
			log.debug("Events unavailable: {}", e.getMessage());
			return List.of();
		}
	}

	/** Scheduling and container start times read from the pods, used when Kubernetes has no events left. */
	private List<DeploymentEvent> podActivity(Found f) {
		List<DeploymentEvent> out = new ArrayList<>();
		for (JsonNode pod : f.pods()) {
			for (JsonNode c : pod.path("status").path("conditions")) {
				if ("PodScheduled".equals(c.path("type").asText()) && "True".equals(c.path("status").asText())) {
					addActivity(out, c.path("lastTransitionTime").asText(null), "DEPLOYING");
				}
			}
			for (JsonNode c : pod.path("status").path("containerStatuses")) {
				addActivity(out, c.path("state").path("running").path("startedAt").asText(null), "RUNNING");
			}
		}
		return out;
	}

	private static void addActivity(List<DeploymentEvent> out, String timestamp, String state) {
		if (timestamp == null || timestamp.isBlank() || "null".equals(timestamp)) {
			return;
		}
		long ms;
		try {
			ms = Instant.parse(timestamp).toEpochMilli();
		} catch (Exception e) {
			return;
		}
		out.add(new DeploymentEvent(ms, "STATE_CHANGED", state, null, null, Instant.ofEpochMilli(ms).toString()));
	}

	/** Records one CPU/memory sample for the deployment, at most one every few seconds. */
	private void sample(Found f) {
		if (f.metrics() == null || f.metrics().path("items").isEmpty()) {
			return;
		}
		long cpu = 0;
		long mem = 0;
		for (JsonNode pod : f.metrics().path("items")) {
			for (JsonNode c : pod.path("containers")) {
				cpu += millicores(c.path("usage").path("cpu").asText("0"));
				mem += bytes(c.path("usage").path("memory").asText("0")) / (1024 * 1024);
			}
		}
		Deque<long[]> s = samples.computeIfAbsent(key(f), k -> new ArrayDeque<>());
		long now = System.currentTimeMillis();
		synchronized (s) {
			if (!s.isEmpty() && now - s.peekLast()[0] < MIN_SAMPLE_GAP_MS) {
				return;
			}
			s.addLast(new long[] { now, cpu, mem });
			while (s.size() > MAX_SAMPLES) {
				s.removeFirst();
			}
		}
	}

	/**
	 * A GET connection to the in-cluster API server with the service account token. A plain blocking connection
	 * rather than the shared HttpClient, because the log of a followed pod needs a socket read timeout (an idle
	 * stream must end) and HttpClient has none for a streamed body.
	 */
	private HttpURLConnection apiConnection(String path, int readTimeoutMillis) throws Exception {
		String host = System.getenv("KUBERNETES_SERVICE_HOST");
		String port = System.getenv().getOrDefault("KUBERNETES_SERVICE_PORT", "443");
		if (host == null || !Files.exists(Path.of(SA_DIR + "token"))) {
			throw new IllegalStateException("not running in a cluster");
		}
		String token = Files.readString(Path.of(SA_DIR + "token")).trim();
		HttpsURLConnection conn = (HttpsURLConnection) URI.create("https://" + host + ":" + port + path).toURL()
				.openConnection();
		conn.setSSLSocketFactory(sslContext().getSocketFactory());
		conn.setRequestMethod("GET");
		conn.setRequestProperty("Authorization", "Bearer " + token);
		conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
		conn.setReadTimeout(readTimeoutMillis);
		return conn;
	}

	/** GET against the in-cluster API server. Null on 404; any other failure throws. */
	private JsonNode k8s(String path) throws Exception {
		String host = System.getenv("KUBERNETES_SERVICE_HOST");
		String port = System.getenv().getOrDefault("KUBERNETES_SERVICE_PORT", "443");
		if (host == null || !Files.exists(Path.of(SA_DIR + "token"))) {
			throw new IllegalStateException("not running in a cluster");
		}
		String token = Files.readString(Path.of(SA_DIR + "token")).trim();
		HttpRequest req = HttpRequest.newBuilder(URI.create("https://" + host + ":" + port + path))
				.header("Authorization", "Bearer " + token).timeout(Duration.ofSeconds(8)).GET().build();
		HttpResponse<String> res = client().send(req, HttpResponse.BodyHandlers.ofString());
		if (res.statusCode() == 404) {
			return null;
		}
		if (res.statusCode() != 200) {
			throw new IllegalStateException("Kubernetes API " + path + " returned " + res.statusCode());
		}
		return mapper.readTree(res.body());
	}

	/** Merge-patch against the in-cluster API server. Any non-200 response throws. */
	private void k8sPatch(String path, String json) throws Exception {
		String host = System.getenv("KUBERNETES_SERVICE_HOST");
		String port = System.getenv().getOrDefault("KUBERNETES_SERVICE_PORT", "443");
		if (host == null || !Files.exists(Path.of(SA_DIR + "token"))) {
			throw new IllegalStateException("not running in a cluster");
		}
		String token = Files.readString(Path.of(SA_DIR + "token")).trim();
		HttpRequest req = HttpRequest.newBuilder(URI.create("https://" + host + ":" + port + path))
				.header("Authorization", "Bearer " + token).header("Content-Type", "application/merge-patch+json")
				.timeout(Duration.ofSeconds(8)).method("PATCH", HttpRequest.BodyPublishers.ofString(json)).build();
		HttpResponse<String> res = client().send(req, HttpResponse.BodyHandlers.ofString());
		if (res.statusCode() != 200) {
			throw new IllegalStateException("Kubernetes API PATCH " + path + " returned " + res.statusCode());
		}
	}

	private HttpClient client() throws Exception {
		if (httpClient == null) {
			httpClient = HttpClient.newBuilder().sslContext(sslContext()).connectTimeout(Duration.ofSeconds(5)).build();
		}
		return httpClient;
	}

	/** TLS context that trusts the cluster CA of the service account. */
	private SSLContext sslContext() throws Exception {
		if (sslContext == null) {
			CertificateFactory cf = CertificateFactory.getInstance("X.509");
			KeyStore ks = KeyStore.getInstance(KeyStore.getDefaultType());
			ks.load(null, null);
			try (FileInputStream in = new FileInputStream(SA_DIR + "ca.crt")) {
				int i = 0;
				for (Certificate c : cf.generateCertificates(in)) {
					ks.setCertificateEntry("k8s-ca-" + i++, c);
				}
			}
			TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
			tmf.init(ks);
			SSLContext ctx = SSLContext.getInstance("TLS");
			ctx.init(null, tmf.getTrustManagers(), null);
			sslContext = ctx;
		}
		return sslContext;
	}

	// ---- helpers ---------------------------------------------------------

	private static List<JsonNode> items(JsonNode list) {
		List<JsonNode> out = new ArrayList<>();
		if (list != null) {
			list.path("items").forEach(out::add);
		}
		return out;
	}

	private static String selectorOf(JsonNode dep) {
		List<String> parts = new ArrayList<>();
		dep.path("spec").path("selector").path("matchLabels").fields()
				.forEachRemaining(e -> parts.add(e.getKey() + "=" + e.getValue().asText()));
		return String.join(",", parts);
	}

	private static String key(Found f) {
		return f.namespace() + "/" + f.deployment().path("metadata").path("name").asText();
	}

	private static String step(boolean done, boolean stopped, boolean failed) {
		return done ? "DONE" : stopped ? "PENDING" : failed ? "FAILED" : "RUNNING";
	}

	private static boolean condition(JsonNode pod, String type) {
		for (JsonNode c : pod.path("status").path("conditions")) {
			if (type.equals(c.path("type").asText()) && "True".equals(c.path("status").asText())) {
				return true;
			}
		}
		return false;
	}

	private boolean containerStarted(JsonNode pod) {
		for (JsonNode c : pod.path("status").path("containerStatuses")) {
			if (c.path("ready").asBoolean(false) || c.path("state").has("running")) {
				return true;
			}
		}
		return false;
	}

	/** A short reason when the rollout is stuck (crash loop, image pull failure, progress deadline). */
	private String failureOf(JsonNode dep, List<JsonNode> pods) {
		for (JsonNode p : pods) {
			for (JsonNode c : p.path("status").path("containerStatuses")) {
				String reason = c.path("state").path("waiting").path("reason").asText("");
				if (BAD_WAITING.contains(reason)) {
					String msg = c.path("state").path("waiting").path("message").asText("");
					return reason + (msg.isBlank() ? "" : ": " + msg);
				}
			}
		}
		for (JsonNode c : dep.path("status").path("conditions")) {
			if ("Progressing".equals(c.path("type").asText()) && "False".equals(c.path("status").asText())) {
				return c.path("reason").asText("ProgressDeadlineExceeded") + ": " + c.path("message").asText("");
			}
		}
		return null;
	}

	private static String stateOf(String reason) {
		return switch (reason) {
			case "Scheduled", "Pulling", "Pulled", "Created" -> "DEPLOYING";
			case "Started" -> "RUNNING";
			case "Killing" -> "STOPPING";
			case "BackOff", "Failed", "FailedScheduling", "FailedCreate", "Unhealthy" -> "FAILED";
			default -> null;
		};
	}

	private static long eventMillis(JsonNode e) {
		for (String f : new String[] { "lastTimestamp", "eventTime", "firstTimestamp" }) {
			String v = e.path(f).asText(null);
			if (v != null && !v.isBlank() && !"null".equals(v)) {
				try {
					return Instant.parse(v).toEpochMilli();
				} catch (Exception ignored) {
					// try the next field
				}
			}
		}
		String created = e.path("metadata").path("creationTimestamp").asText(null);
		return created == null ? 0 : Instant.parse(created).toEpochMilli();
	}

	private static long millicores(String q) {
		try {
			if (q.endsWith("n")) {
				return Long.parseLong(q.substring(0, q.length() - 1)) / 1_000_000;
			}
			if (q.endsWith("u")) {
				return Long.parseLong(q.substring(0, q.length() - 1)) / 1_000;
			}
			if (q.endsWith("m")) {
				return Long.parseLong(q.substring(0, q.length() - 1));
			}
			return (long) (Double.parseDouble(q) * 1000);
		} catch (NumberFormatException e) {
			return 0;
		}
	}

	private static long bytes(String q) {
		String[][] units = { { "Ki", "1024" }, { "Mi", "1048576" }, { "Gi", "1073741824" }, { "k", "1000" },
				{ "M", "1000000" }, { "G", "1000000000" } };
		try {
			for (String[] u : units) {
				if (q.endsWith(u[0])) {
					return Long.parseLong(q.substring(0, q.length() - u[0].length())) * Long.parseLong(u[1]);
				}
			}
			return Long.parseLong(q);
		} catch (NumberFormatException e) {
			return 0;
		}
	}

	/** Same normalisation the deployer applies to deployment names. */
	private static String sanitize(String n) {
		return n.toLowerCase().replaceAll("[^a-z0-9-]+", "-").replaceAll("-+", "-").replaceAll("^-|-$", "");
	}

	// ---- fallback through the builder-deployer ----------------------------

	private DeploymentStatus deployerStatus(String name) {
		JsonNode dep = find(name);
		int replicas = dep.path("replicas").asInt(0);
		int ready = dep.path("ready_replicas").asInt(0);
		String state = replicas == 0 ? "STOPPED" : ready >= replicas ? "RUNNING" : "DEPLOYING";
		String message = replicas == 0 ? "Deployment is scaled to zero"
				: "Deployment is " + ("RUNNING".equals(state) ? "running" : "starting") + " (" + ready + "/" + replicas
						+ " replicas ready)";
		String stepState = "RUNNING".equals(state) ? "DONE" : replicas == 0 ? "PENDING" : "RUNNING";
		String created = dep.path("created_at").isNull() ? null : dep.path("created_at").asText(null);
		return new DeploymentStatus(name, state, message, created, null, null,
				List.of(new DeploymentStep("Container deployment", stepState)),
				new DeploymentRegistration("NONE", null, null), List.of(), 1L);
	}

	private JsonNode find(String name) {
		if (deployerUrl == null || deployerUrl.isBlank()) {
			throw new ResourceNotFoundException("Run not found");
		}
		for (String ns : namespaces()) {
			try {
				String url = UriComponentsBuilder.fromHttpUrl(deployerUrl.replaceAll("/+$", ""))
						.path("/api/list-deployments").queryParam("namespace", ns).toUriString();
				JsonNode body = restTemplate.getForObject(url, JsonNode.class);
				if (body != null) {
					for (JsonNode d : body.path("deployments")) {
						if (sanitize(name).equals(sanitize(d.path("name").asText()))) {
							return d;
						}
					}
				}
			} catch (Exception e) {
				log.warn("Container deployment lookup failed in namespace {}: {}", ns, e.getMessage());
			}
		}
		throw new ResourceNotFoundException("Run not found");
	}
}
