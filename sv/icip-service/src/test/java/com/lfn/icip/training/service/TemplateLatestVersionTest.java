package com.lfn.icip.training.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.PageImpl;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.dto.TrainingDtos.TemplateView;
import com.lfn.icip.training.model.TrainingTemplate;
import com.lfn.icip.training.model.enums.Framework;
import com.lfn.icip.training.repository.TrainingTemplateRepository;

/** The catalog lists one row per template: its latest version, disabled ones included. */
class TemplateLatestVersionTest {

	private static TrainingTemplate version(long id, String name, int version, boolean active) {
		TrainingTemplate t = new TrainingTemplate();
		t.setId(id);
		t.setName(name);
		t.setVersion(version);
		t.setFramework(Framework.PYTORCH);
		t.setImage("img");
		t.setActive(active);
		t.setParamSchema("{\"type\":\"object\"}");
		t.setWorkflowDef("{}");
		t.setTags("[\"vision\"]");
		return t;
	}

	@Test
	void listKeepsTheLatestVersionOfEachTemplateAndTheEnabledFlag() {
		TrainingTemplateRepository repo = mock(TrainingTemplateRepository.class);
		// The repository returns name ASC, version DESC: the first row per name is the latest version.
		when(repo.findByProjectIdOrderByNameAscVersionDesc(anyLong(), any(Pageable.class))).thenReturn(new PageImpl<>(List.of(
				version(2, "ResNet", 3, true), version(1, "ResNet", 2, true), version(3, "XGB", 1, false))));

		List<TemplateView> out = new TrainingTemplateService(repo, new ObjectMapper()).list(42L);

		assertThat(out).extracting(TemplateView::name, TemplateView::version, TemplateView::enabled)
				.containsExactly(org.assertj.core.groups.Tuple.tuple("ResNet", 3, true),
						org.assertj.core.groups.Tuple.tuple("XGB", 1, false));
		assertThat(out.get(0).tags()).containsExactly("vision");
	}
}
