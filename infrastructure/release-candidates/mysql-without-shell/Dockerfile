# Linux amd64 candidate. Only the optional MySQL Shell RPM is removed.
FROM docker.io/library/mysql@sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1
RUN rpm -e --test mysql-shell \
    && rpm -e mysql-shell \
    && ! command -v mysqlsh \
    && mysqld --version \
    && mysql --version \
    && mysqladmin --version \
    && mysqldump --version
