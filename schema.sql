-- Reference only: the app and the consumer create these tables automatically.

CREATE TABLE IF NOT EXISTS events (
      id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
      meta_id CHAR(36) NOT NULL,
      wiki VARCHAR(64) NOT NULL,
      server_url VARCHAR(255) NOT NULL,
      namespace INT NULL,
      title VARCHAR(512) NOT NULL DEFAULT '',
      user VARCHAR(255) NOT NULL,
      type VARCHAR(16) NOT NULL,
      log_type VARCHAR(64) NULL,
      log_action VARCHAR(64) NULL,
      rev_new BIGINT UNSIGNED NULL,
      rev_old BIGINT UNSIGNED NULL,
      len_old INT NULL,
      len_new INT NULL,
      minor TINYINT(1) NOT NULL DEFAULT 0,
      bot TINYINT(1) NOT NULL DEFAULT 0,
      comment TEXT NULL,
      ts DATETIME NOT NULL,
      UNIQUE KEY uq_meta (meta_id),
      KEY idx_ts (ts),
      KEY idx_user_ts (user, ts),
      KEY idx_wiki_ts (wiki, ts)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS state (
      name VARCHAR(64) PRIMARY KEY,
      val TEXT NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS allowed_users (
      username VARCHAR(255) PRIMARY KEY,
      role ENUM('viewer','admin') NOT NULL DEFAULT 'viewer',
      added_by VARCHAR(255) NULL,
      added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS tracked_users (
      username VARCHAR(255) PRIMARY KEY,
      note VARCHAR(255) NULL,
      added_by VARCHAR(255) NULL,
      added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
