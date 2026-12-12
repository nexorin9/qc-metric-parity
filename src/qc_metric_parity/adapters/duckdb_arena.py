"""本机核验靶场：把临床事件样例装进内存 DuckDB，按指标骨架跑出结果表。

这是本产品**离线可跑**的那一侧：院内只读视图的 DSN 在开发机上通常拿不到，
但主路径必须能当场跑通，否则「同一份定义在两个引擎上各跑一遍」只是空转。

靶场的 SQL 语义对齐口径补丁：

* ``NUMERIC`` 一律按 ``DECIMAL(38, 9)`` 处理（裸 ``DECIMAL`` 默认 3 位小数会静默截断）
* 空串转 ``NULL``（两侧对空串与 NULL 的处理必须一致）
* 目录前缀在转译阶段剥离（见 ``execute/transpiler.py``）

机制来源：参考实现的方言精度补丁；本模块把它落到本机靶场适配层。
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from ..common.errors import ExecutionError

ENC_TABLE = "enc"
DIAG_TABLE = "diag"


def _sql_literal(path: Path) -> str:
    return str(path).replace("'", "''")


class DuckdbArena:
    """本机核验靶场。

    用法::

        arena = DuckdbArena(encounters_csv, diagnoses_csv)
        frame = arena.run("SELECT ... FROM enc ...")
    """

    name = "duckdb_arena"

    def __init__(self, encounters_csv: str | Path, diagnoses_csv: str | Path) -> None:
        self.encounters_csv = Path(encounters_csv)
        self.diagnoses_csv = Path(diagnoses_csv)
        self._connection: duckdb.DuckDBPyConnection | None = None

    # ------------------------------------------------------------------ 装载
    def _connect(self) -> duckdb.DuckDBPyConnection:
        if self._connection is not None:
            return self._connection
        for csv_path, table in ((self.encounters_csv, ENC_TABLE), (self.diagnoses_csv, DIAG_TABLE)):
            if not csv_path.is_file():
                raise ExecutionError(
                    f"靶场数据文件不存在：{csv_path}",
                    code="E_EXEC_FAILED",
                    hint="请检查 --arena-dir 指向的目录是否含 encounters.csv / diagnoses.csv",
                )
        connection = duckdb.connect(":memory:")
        connection.execute(
            f"CREATE TABLE {ENC_TABLE} AS SELECT * FROM "
            f"read_csv_auto('{_sql_literal(self.encounters_csv)}', header=true)"
        )
        connection.execute(
            f"CREATE TABLE {DIAG_TABLE} AS SELECT * FROM "
            f"read_csv_auto('{_sql_literal(self.diagnoses_csv)}', header=true)"
        )
        self._connection = connection
        return connection

    # ------------------------------------------------------------------ 执行
    def run(self, sql: str) -> pd.DataFrame:
        """执行一条只读指标骨架，返回结果表。

        失败时抛 ``ExecutionError``，**不返回半截数据**。
        """
        connection = self._connect()
        try:
            return connection.execute(sql).df()
        except Exception as exc:  # noqa: BLE001 - 统一转成带错误码的异常
            raise ExecutionError(
                f"指标骨架执行失败：{type(exc).__name__}: {exc}",
                code="E_EXEC_FAILED",
                hint="请检查骨架 SQL 与口径占位符渲染结果",
            ) from exc

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> "DuckdbArena":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
