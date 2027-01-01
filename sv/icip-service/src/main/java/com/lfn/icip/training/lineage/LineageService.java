package com.lfn.icip.training.lineage;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.exception.TrainingException.ValidationException;
import com.lfn.icip.training.model.LineageEdge;
import com.lfn.icip.training.model.LineageNode;
import com.lfn.icip.training.model.enums.LineageKind;
import com.lfn.icip.training.model.enums.LineageRelation;
import com.lfn.icip.training.repository.LineageEdgeRepository;
import com.lfn.icip.training.repository.LineageNodeRepository;

import jakarta.persistence.EntityManager;
import jakarta.persistence.PersistenceContext;
import lombok.RequiredArgsConstructor;

/** Lineage graph. Traversal is a MySQL 8 recursive CTE, bounded by depth (default 3, max 6). */
@Service
@RequiredArgsConstructor
public class LineageService {

	public static final int DEFAULT_DEPTH = 3;
	public static final int MAX_DEPTH = 6;

	public record NodeView(Long id, LineageKind kind, String ref) {
	}

	public record EdgeView(Long from, Long to, LineageRelation relation) {
	}

	public record LineageView(List<NodeView> nodes, List<EdgeView> edges) {
	}

	private static final String DOWNSTREAM_SQL = """
			WITH RECURSIVE walk (node_id, depth) AS (
			  SELECT id, 0 FROM lineage_node WHERE kind = :kind AND ref = :ref
			  UNION
			  SELECT e.to_node_id, w.depth + 1 FROM walk w JOIN lineage_edge e ON e.from_node_id = w.node_id WHERE w.depth < :depth
			)
			SELECT DISTINCT node_id FROM walk
			""";

	private static final String UPSTREAM_SQL = """
			WITH RECURSIVE walk (node_id, depth) AS (
			  SELECT id, 0 FROM lineage_node WHERE kind = :kind AND ref = :ref
			  UNION
			  SELECT e.from_node_id, w.depth + 1 FROM walk w JOIN lineage_edge e ON e.to_node_id = w.node_id WHERE w.depth < :depth
			)
			SELECT DISTINCT node_id FROM walk
			""";

	private final LineageNodeRepository nodeRepository;
	private final LineageEdgeRepository edgeRepository;
	private final ObjectMapper mapper;

	@PersistenceContext
	private EntityManager em;

	/** Records an edge from an SDK LINEAGE event: {from:{kind,ref}, to:{kind,ref}, relation}. */
	@Transactional
	public void record(JsonNode payload) {
		LineageNode from = upsertNode(parseKind(payload.path("from").path("kind").asText()),
				payload.path("from").path("ref").asText());
		LineageNode to = upsertNode(parseKind(payload.path("to").path("kind").asText()),
				payload.path("to").path("ref").asText());
		LineageRelation relation = parseRelation(payload.path("relation").asText());
		if (edgeRepository.findByFromNodeIdAndToNodeIdAndRelation(from.getId(), to.getId(), relation).isEmpty()) {
			LineageEdge edge = new LineageEdge();
			edge.setFromNodeId(from.getId());
			edge.setToNodeId(to.getId());
			edge.setRelation(relation);
			edgeRepository.save(edge);
		}
	}

	@Transactional
	public LineageNode upsertNode(LineageKind kind, String ref) {
		if (ref == null || ref.isBlank()) {
			throw new ValidationException("lineage ref is required");
		}
		return nodeRepository.findByKindAndRef(kind, ref).orElseGet(() -> {
			LineageNode n = new LineageNode();
			n.setKind(kind);
			n.setRef(ref);
			return nodeRepository.save(n);
		});
	}

	/** Subgraph reachable from (kind, ref) within depth, following edges downstream or upstream. */
	@Transactional(readOnly = true)
	public LineageView query(LineageKind kind, String ref, String direction, Integer depth) {
		int d = depth == null ? DEFAULT_DEPTH : Math.min(Math.max(depth, 1), MAX_DEPTH);
		String sql = "UPSTREAM".equalsIgnoreCase(direction) ? UPSTREAM_SQL : DOWNSTREAM_SQL;
		@SuppressWarnings("unchecked")
		List<Number> rows = em.createNativeQuery(sql)
				.setParameter("kind", kind.name())
				.setParameter("ref", ref)
				.setParameter("depth", d)
				.getResultList();
		Set<Long> ids = new LinkedHashSet<>();
		rows.forEach(n -> ids.add(n.longValue()));
		if (ids.isEmpty()) {
			return new LineageView(List.of(), List.of());
		}
		List<NodeView> nodes = new ArrayList<>();
		nodeRepository.findAllById(ids).forEach(n -> nodes.add(new NodeView(n.getId(), n.getKind(), n.getRef())));
		List<EdgeView> edges = new ArrayList<>();
		edgeRepository.findByFromNodeIdInAndToNodeIdIn(ids, ids)
				.forEach(e -> edges.add(new EdgeView(e.getFromNodeId(), e.getToNodeId(), e.getRelation())));
		return new LineageView(nodes, edges);
	}

	private static LineageKind parseKind(String raw) {
		try {
			return LineageKind.valueOf(raw.trim().toUpperCase());
		} catch (RuntimeException e) {
			throw new ValidationException("Unknown lineage kind: " + raw);
		}
	}

	private static LineageRelation parseRelation(String raw) {
		try {
			return LineageRelation.valueOf(raw.trim().toUpperCase());
		} catch (RuntimeException e) {
			throw new ValidationException("Unknown lineage relation: " + raw);
		}
	}
}
