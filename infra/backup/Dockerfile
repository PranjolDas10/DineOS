# pg_dump/pg_restore matching the server (same major version) plus rclone for S3 storage.
FROM postgres:18
COPY --from=rclone/rclone:1.71 /usr/local/bin/rclone /usr/local/bin/rclone
COPY backup.sh restore.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/backup.sh /usr/local/bin/restore.sh
USER postgres
CMD ["backup.sh", "--nightly"]
