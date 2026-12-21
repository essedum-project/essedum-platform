package com.lfn.icip.training.service;

import java.io.FileInputStream;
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
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;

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
import com.lfn.icip.icipwebeditor.model.ICIPMLFederatedModel;
import com.lfn.icip.icipwebeditor.model.dto.ICIPMLFederatedModelDTO;
import com.lfn.icip.icipwebeditor.service.IICIPMLFederatedModelService;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentCheckpoints;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentOperation;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvent;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentEvents;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricPoint;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentMetricSeries;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentRegistration;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStatus;
import com.lfn.icip.training.dto.DeploymentDtos.DeploymentStep;
import com.lfn.icip.training.exception.TrainingException.ResourceNotFoundException;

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
	private static final int MAX_SAMPLES = 60;
	private static final long MIN_SAMPLE_GAP_MS = 5000;
	private static final Set<String> BAD_WAITING = Set.of("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull",
			"CreateContainerConfigError", "CreateContainerError", "InvalidImageName");

	private final RestTemplate restTemplate = new RestTemplate();
	@Autowired
	private IICIPMLFederatedModelService models;
	private final ObjectMapper mapper = new ObjectMapper();
	private final Map<String, Deque<long[]>> samples = new ConcurrentHashMap<>();
	private volatile HttpClient httpClient;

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
			ICIPMLFederatedModelDTO model = existing == null || existing.isEmpty() ? null : existing.getFirst();
			if (model == null && "RUNNING".equals(state)) {
				model = saveModel(name, modelOrg);
			}
			return model == null ? new DeploymentRegistration("NONE", null, null)
					: new DeploymentRegistration("REGISTERED", String.valueOf(model.getId()), model.getName(), null);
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
		models.savemodel(model);
		return models.getModelByFedModelNameAndOrg(name, org).getFirst();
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
				List<JsonNode> sets = items(k8s("/apis/apps/v1/namespaces/" + ns + "/replicasets" + q));
				JsonNode metrics = null;
				try {
					metrics = k8s("/apis/metrics.k8s.io/v1beta1/namespaces/" + ns + "/pods" + q);
				} catch (Exception e) {
					log.debug("Pod metrics unavailable for {}: {}", name, e.getMessage());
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
			httpClient = HttpClient.newBuilder().sslContext(ctx).connectTimeout(Duration.ofSeconds(5)).build();
		}
		return httpClient;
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
