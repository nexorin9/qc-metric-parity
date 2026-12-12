"""差异矩阵快照（增量入库，同一期重跑追加不覆盖）。

每次对拍产出一张可回放的差异矩阵：按 ``指标 × 期间 × 口径版本 × 批次号``
追加入库。上报截止前夜重跑会写入**新批次**，旧批次保留并标 ``superseded=1``
（不是删除），因此上一版结果随时可以按批次号取回。

老批次可导出成归档 JSON 后标 ``archived=1`` 从热库迁出；导出按批次号去重，
重复执行不会把已有归档写空。

数据契约与 ``engine.diff_matrix.DiffRow`` 同源：``matrix_json`` 存整行结构化
数据（含分类结论与归因证据），``content_hash`` 是稳定哈希，便于事后核对
「归档里的这一批是不是当时那一批」。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

from ..common.errors import QcMetricParityError
from ..engine.diff_matrix import DiffRow
from .db import connect as db_connect

__all__ = [
    "SnapshotBatch",
    "ArchiveResult",
    "content_hash",
    "make_batch_id",
    "append_snapshot",
    "get_batch",
    "get_matrix",
    "list_batches",
    "archive_old_batches",
    "SnapshotStore",
]

#: db.py 建表时还没有归档列，这里按「缺列才加」的方式做幂等迁移。
_ARCHIVE_COLUMNS = {"archived": "INTEGER NOT NULL DEFAULT 0", "archived_at": "TEXT"}


def ensure_schema(connection: sqlite3.Connection) -> None:
    """给快照表补齐归档列（已存在则不动，可重复调用）。"""
    existing = {
        row["name"] for row in connection.execute("PRAGMA table_info(diff_snapshot)").fetchall()
    }
    for name, ddl in _ARCHIVE_COLUMNS.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE diff_snapshot ADD COLUMN {name} {ddl}")
    connection.commit()


def content_hash(rows: Iterable[DiffRow] | Iterable[Mapping[str, Any]]) -> str:
    """快照内容哈希（键排序后序列化，dict 顺序不影响结果）。"""
    payload = [_normalize(item) for item in rows]
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize(item: DiffRow | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(item, DiffRow):
        return asdict(item)
    return dict(item)


def make_batch_id(
    metric: str,
    period: str,
    version: str,
    rows: Sequence[DiffRow],
    created_at: datetime | None = None,
) -> str:
    """生成批次号：运行时间戳 + 内容哈希（再带短随机尾防同秒同内容撞号）。"""
    stamp = (created_at or datetime.now()).strftime("%Y%m%dT%H%M%S%f")
    digest = content_hash(rows)[:12]
    return f"{metric}-{period}-{version}-{stamp}-{digest}-{uuid4().hex[:6]}"


@dataclass(frozen=True)
class SnapshotBatch:
    """一批可回放的差异矩阵快照。"""

    id: int
    metric_code: str
    period: str
    caliber_version: str
    batch_id: str
    content_digest: str
    rows: list[DiffRow]
    superseded: bool
    archived: bool
    created_at: str

    def matrix(self) -> list[dict[str, object]]:
        """按界面列契约返回内容（导出与界面共用同一份行数据）。"""
        return [row.to_row() for row in self.rows]


@dataclass(frozen=True)
class ArchiveResult:
    """一次归档的结果。"""

    path: Path
    count: int
    total: int


class SnapshotStore:
    """差异快照仓储（薄封装，函数式接口同样可用）。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection
        ensure_schema(connection)

    @classmethod
    def open(cls, db_path: str | Path) -> "SnapshotStore":
        return cls(db_connect(db_path))

    def append(
        self,
        metric: str,
        period: str,
        version: str,
        batch_id: str,
        rows: Sequence[DiffRow],
    ) -> SnapshotBatch:
        return append_snapshot(self._conn, metric, period, version, batch_id, rows)

    def get(self, batch_id: str) -> SnapshotBatch:
        return get_batch(self._conn, batch_id)

    def list(
        self, metric: str | None = None, period: str | None = None, version: str | None = None
    ) -> list[SnapshotBatch]:
        return list_batches(self._conn, metric, period, version)

    def archive(self, older_than: str | datetime, path: str | Path) -> ArchiveResult:
        return archive_old_batches(self._conn, older_than, path)


def append_snapshot(
    connection: sqlite3.Connection,
    metric: str,
    period: str,
    version: str,
    batch_id: str,
    rows: Sequence[DiffRow],
) -> SnapshotBatch:
    """追加一批快照；同口径同期的旧批次标 ``superseded=1``，不删除。"""
    ensure_schema(connection)
    digest = content_hash(rows)
    created = datetime.now().isoformat(timespec="seconds")
    payload = json.dumps([_normalize(row) for row in rows], ensure_ascii=False, sort_keys=True)

    existing = connection.execute(
        "SELECT * FROM diff_snapshot WHERE batch_id=?", (batch_id,)
    ).fetchone()
    if existing is not None:
        return _to_batch(existing)

    try:
        connection.execute(
            "INSERT INTO diff_snapshot"
            "(metric_code, period, caliber_version, batch_id, content_hash, matrix_json, "
            "superseded, created_at) VALUES (?,?,?,?,?,?,0,?)",
            (metric, period, version, batch_id, digest, payload, created),
        )
    except sqlite3.IntegrityError as exc:  # 同批次重复写视为幂等
        row = connection.execute(
            "SELECT * FROM diff_snapshot WHERE "
            "metric_code=? AND period=? AND caliber_version=? AND batch_id=?",
            (metric, period, version, batch_id),
        ).fetchone()
        if row is not None:
            return _to_batch(row)
        raise QcMetricParityError(
            f"快照批次写入冲突：{batch_id}",
            code="E_OUTPUT_WRITE",
            hint="请换一个批次号重试",
        ) from exc

    # 旧批次仍保留在库里，只打「已被新批次替代」标记。
    connection.execute(
        "UPDATE diff_snapshot SET superseded=1 WHERE metric_code=? AND period=? "
        "AND caliber_version=? AND batch_id<>? AND superseded=0",
        (metric, period, version, batch_id),
    )
    connection.commit()
    row = connection.execute(
        "SELECT * FROM diff_snapshot WHERE batch_id=?", (batch_id,)
    ).fetchone()
    return _to_batch(row)


def get_batch(connection: sqlite3.Connection, batch_id: str) -> SnapshotBatch:
    """按批次号取回完整差异矩阵；批次不存在时报错并给排查建议。"""
    ensure_schema(connection)
    row = connection.execute(
        "SELECT * FROM diff_snapshot WHERE batch_id=?", (batch_id,)
    ).fetchone()
    if row is None:
        raise QcMetricParityError(
            f"快照批次不存在：{batch_id}",
            code="E_OUTPUT_WRITE",
            hint="请用 list_batches 核对批次号，或从归档文件恢复",
        )
    return _to_batch(row)


def get_matrix(connection: sqlite3.Connection, batch_id: str) -> list[dict[str, object]]:
    """取回一批快照的界面列内容（与导出列同源）。"""
    return get_batch(connection, batch_id).matrix()


def list_batches(
    connection: sqlite3.Connection,
    metric: str | None = None,
    period: str | None = None,
    version: str | None = None,
) -> list[SnapshotBatch]:
    """按指标 / 期间 / 口径版本筛选批次（落库顺序）。"""
    ensure_schema(connection)
    clauses: list[str] = []
    params: list[str] = []
    for column, value in (
        ("metric_code", metric),
        ("period", period),
        ("caliber_version", version),
    ):
        if value is not None:
            clauses.append(f"{column}=?")
            params.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"SELECT * FROM diff_snapshot{where} ORDER BY id", params
    ).fetchall()
    return [_to_batch(row) for row in rows]


def archive_old_batches(
    connection: sqlite3.Connection,
    older_than: str | datetime,
    path: str | Path,
) -> ArchiveResult:
    """把老批次导出成归档 JSON 后标 ``archived=1``；重复执行不丢已有归档。"""
    ensure_schema(connection)
    cutoff = older_than.isoformat(timespec="seconds") if isinstance(older_than, datetime) else older_than
    archive_path = Path(path)
    rows = connection.execute(
        "SELECT * FROM diff_snapshot WHERE created_at<? AND archived=0 ORDER BY id", (cutoff,)
    ).fetchall()

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        total = _read_archive(archive_path)
        return ArchiveResult(archive_path, 0, len(total))

    archived = [_archive_entry(row) for row in rows]
    merged = {item["batch_id"]: item for item in _read_archive(archive_path)}
    merged.update({item["batch_id"]: item for item in archived})
    archive_path.write_text(
        json.dumps(list(merged.values()), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    connection.executemany(
        "UPDATE diff_snapshot SET archived=1, archived_at=? WHERE id=?",
        [(datetime.now().isoformat(timespec="seconds"), int(row["id"])) for row in rows],
    )
    connection.commit()
    return ArchiveResult(archive_path, len(archived), len(merged))


def _read_archive(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QcMetricParityError(
            f"归档文件无法读取：{path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查归档文件是否完整、是否正被其他程序占用",
        ) from exc
    return list(data) if isinstance(data, list) else []


def _archive_entry(row: sqlite3.Row) -> dict[str, Any]:
    batch = _to_batch(row)
    return {
        "batch_id": batch.batch_id,
        "metric_code": batch.metric_code,
        "period": batch.period,
        "caliber_version": batch.caliber_version,
        "content_hash": batch.content_digest,
        "superseded": batch.superseded,
        "created_at": batch.created_at,
        "rows": [asdict(item) for item in batch.rows],
    }


def _to_batch(row: sqlite3.Row) -> SnapshotBatch:
    raw = json.loads(row["matrix_json"])
    return SnapshotBatch(
        id=int(row["id"]),
        metric_code=str(row["metric_code"]),
        period=str(row["period"]),
        caliber_version=str(row["caliber_version"]),
        batch_id=str(row["batch_id"]),
        content_digest=str(row["content_hash"]),
        rows=[_row_from_dict(item) for item in raw],
        superseded=bool(row["superseded"]),
        archived=bool(row["archived"]) if "archived" in row.keys() else False,
        created_at=str(row["created_at"]),
    )


def _row_from_dict(data: Mapping[str, Any]) -> DiffRow:
    """从 JSON 还原 DiffRow（嵌套的 Verdict / AttributionEvidence 一并还原）。"""
    from ..classify.attribution import AttributionEvidence
    from ..classify.classifier import Verdict

    verdict = Verdict(**dict(data["verdict"]))
    attribution_data = dict(data["attribution"])
    attribution_data["dimensions"] = tuple(attribution_data.get("dimensions") or ())
    attribution = AttributionEvidence(**attribution_data)
    fields = {key: value for key, value in data.items() if key not in ("verdict", "attribution")}
    return DiffRow(verdict=verdict, attribution=attribution, **fields)
