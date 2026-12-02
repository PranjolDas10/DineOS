-- Slow-query statistics (the server preloads the library; see infra/docker-compose.yml).
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
