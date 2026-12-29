"""Read-only PostgreSQL and MySQL collectors (retained legacy behaviour)."""

from __future__ import annotations

import asyncio
from typing import Any

from ..core.config import env_value
from ..domain.schemas import CheckResult
from .common import MissingCredential


class DatabaseChecksMixin:
    async def check_postgres(self, item: dict[str, Any], started: float) -> CheckResult:
        try:
            import psycopg

            params = self._database_params(item)
            connection = await psycopg.AsyncConnection.connect(**params, connect_timeout=8)
            async with connection:
                await connection.set_read_only(True)
                async with connection.cursor() as cursor:
                    await cursor.execute(
                        "SELECT current_database(), pg_database_size(current_database())"
                    )
                    database_name, size = await cursor.fetchone()
                    await cursor.execute("SELECT count(*) FROM pg_stat_activity")
                    connections = (await cursor.fetchone())[0]
                    await cursor.execute(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE xact_start < now() - interval '10 minutes'"
                    )
                    long_transactions = (await cursor.fetchone())[0]
                    await cursor.execute(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted"
                    )
                    lock_waits = (await cursor.fetchone())[0]
            status = "WARNING" if long_transactions or lock_waits else "OK"
            return self._result(
                item,
                status,
                f"PostgreSQL 查询成功；连接 {connections}；长事务 {long_transactions}；"
                f"锁等待 {lock_waits}",
                started,
                {
                    "database": database_name,
                    "size_bytes": size,
                    "connections": connections,
                    "long_transactions": long_transactions,
                    "lock_waits": lock_waits,
                },
            )
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)

    async def check_mysql(self, item: dict[str, Any], started: float) -> CheckResult:
        try:
            import pymysql

            params = self._database_params(item)
            params["database"] = params.pop("dbname")
            connection = await asyncio.to_thread(
                pymysql.connect,
                **params,
                connect_timeout=8,
                read_timeout=8,
                autocommit=False,
            )
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET SESSION TRANSACTION READ ONLY")
                    cursor.execute("SHOW STATUS LIKE 'Threads_connected'")
                    connections = int(cursor.fetchone()[1])
                    cursor.execute("SELECT DATABASE()")
                    database_name = cursor.fetchone()[0]
                    cursor.execute(
                        "SELECT COALESCE(SUM(data_length + index_length), 0) "
                        "FROM information_schema.tables "
                        "WHERE table_schema = DATABASE()"
                    )
                    size = int(cursor.fetchone()[0])
                    connection.rollback()
            finally:
                connection.close()
            return self._result(
                item,
                "OK",
                f"MySQL 查询成功；连接 {connections}",
                started,
                {
                    "database": database_name,
                    "size_bytes": size,
                    "connections": connections,
                },
            )
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)

    def _database_params(self, item: dict[str, Any]) -> dict[str, Any]:
        values = {
            "host": env_value(item, "host"),
            "port": env_value(item, "port"),
            "user": env_value(item, "username"),
            "password": env_value(item, "password"),
            "dbname": env_value(item, "database"),
        }
        missing = [key for key, value in values.items() if value in {None, ""}]
        if missing:
            raise MissingCredential(f"缺少数据库环境变量: {', '.join(missing)}")
        values["port"] = int(values["port"])
        return values
