package com.lfn.icip.training.util;

import java.util.ArrayList;
import java.util.List;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import com.lfn.ai.comm.lib.util.HeadersUtil;
import com.lfn.ai.comm.lib.util.ICIPUtils;
import com.lfn.iamp.usm.repository.UsmRolePermissionsRepository;
import com.lfn.iamp.usm.service.UserProjectRoleService;
import com.lfn.icip.training.exception.TrainingException.ForbiddenException;

import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;

/**
 * Named MTaaS permission training:run, checked against the caller's roles in the current project
 * (usm_role_permissions). This is on top of the URL-level check in CustomAuthorizationManager, so a role that is mapped
 * to the training URLs still needs the named permission. Disabled together with the URL check by
 * apipermission.disable_api_security_validation=true (local development).
 */
@Component
@RequiredArgsConstructor
public class TrainingPermissions {

	public static final String RUN = "training:run";

	private final UserProjectRoleService userProjectRoleService;
	private final UsmRolePermissionsRepository rolePermissions;

	@Value("${apipermission.disable_api_security_validation:false}")
	private String securityDisabled;

	@Value("${security.claim:email}")
	private String claim;

	/** 403 unless one of the caller's roles in the Project header's project holds {@code permission}. */
	public void require(String permission) {
		if ("true".equalsIgnoreCase(securityDisabled)) {
			return;
		}
		HttpServletRequest request = currentRequest();
		if (request == null) {
			throw new ForbiddenException("Missing permission " + permission);
		}
		List<Integer> roles = rolesOf(request);
		if (roles.isEmpty() || rolePermissions.countByRoleIdInAndPermissionName(roles, permission) == 0) {
			throw new ForbiddenException("Missing permission " + permission);
		}
	}

	/** Same role resolution as CustomAuthorizationManager: the role header if the user holds it, else all mapped roles. */
	private List<Integer> rolesOf(HttpServletRequest request) {
		List<Integer> roles = new ArrayList<>();
		try {
			Integer projectId = HeadersUtil.getProjectId(request);
			if (projectId == null) {
				return roles;
			}
			String user = ICIPUtils.getUser(claim);
			Integer roleId = HeadersUtil.getRoleId(request);
			String roleName = HeadersUtil.getRoleName(request);
			if (roleId != null) {
				if (userProjectRoleService.isRoleExistsByUserAndProjectIdAndRoleId(user, projectId, roleId)) {
					roles.add(roleId);
				}
			} else if (roleName != null) {
				Integer role = userProjectRoleService.getRoleIdByUserAndProjectIdAndRoleName(user, projectId, roleName);
				if (role != null) {
					roles.add(role);
				}
			} else {
				roles.addAll(userProjectRoleService.getMappedRolesForUserLoginAndProject(user, projectId));
			}
		} catch (Exception e) {
			roles.clear();
		}
		return roles;
	}

	private static HttpServletRequest currentRequest() {
		return RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attrs ? attrs.getRequest() : null;
	}
}
