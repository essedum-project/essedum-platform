package com.lfn.icip.training.admission;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Optional;

import javax.sql.DataSource;

/**
 * MySQL named lock (GET_LOCK / RELEASE_LOCK) held on a dedicated connection, so only one ICIP replica admits
 * for a given compute target at a time. Non-blocking: if another replica holds it, the caller simply skips.
 */
public final class AdvisoryLock implements AutoCloseable {

	private final Connection connection;
	private final String name;

	private AdvisoryLock(Connection connection, String name) {
		this.connection = connection;
		this.name = name;
	}

	public static Optional<AdvisoryLock> tryAcquire(DataSource dataSource, String name) throws SQLException {
		Connection c = dataSource.getConnection();
		boolean acquired = false;
		try (PreparedStatement ps = c.prepareStatement("SELECT GET_LOCK(?, 0)")) {
			ps.setString(1, name);
			try (ResultSet rs = ps.executeQuery()) {
				acquired = rs.next() && rs.getInt(1) == 1;
			}
		} finally {
			if (!acquired) {
				c.close();
			}
		}
		return acquired ? Optional.of(new AdvisoryLock(c, name)) : Optional.empty();
	}

	@Override
	public void close() throws SQLException {
		try (PreparedStatement ps = connection.prepareStatement("SELECT RELEASE_LOCK(?)")) {
			ps.setString(1, name);
			ps.executeQuery().close();
		} finally {
			connection.close();
		}
	}
}
